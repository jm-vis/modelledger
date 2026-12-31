"""The steps of the workflow that publishes this project to PyPI and npm.

    release_packages.py verify  <tag>                      the tag, its commit and the package files belong together
    release_packages.py test                               the test command of the project
    release_packages.py build   <folder>                   build every package once, into a new folder
    release_packages.py inspect <folder>                   compare the packages with the commit, give their SHA-256
    release_packages.py try     <folder>                   install each package on its own and call it
    release_packages.py pending <register> <folder> <out>  ask the register, lay out the files it does not have yet
    release_packages.py confirm                            wait for the version in both registers, install it from there

The working directory is the repository. What differs from project to project stands in `.github/publish.json`. The files
of a package are compared with the commit in Git, never with the files that lie in the folder. `pending` and `confirm`
expect the result of `inspect` in the variable SUMS. Return values: 0 done, 1 stopped, with the reason on the error output.

It needs Git, Python 3.12 with nothing but its standard library, and for `build` also uv and npm.
"""

from __future__ import annotations

import argparse
import contextlib
import email
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import tomllib
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import NamedTuple

SETTINGS = ".github/publish.json"
PYPI, SIMPLE, NPM = "https://pypi.org/pypi", "https://pypi.org/simple", "https://registry.npmjs.org"
WAIT, PAUSE = 900.0, 15.0  # seconds: how long `confirm` waits for a version, and between two questions
ANSWER = 60.0  # seconds: how long a register may take for one answer
NODE_LEAST, NPM_LEAST = (22, 14, 0), (11, 5, 1)  # npm accepts an upload without a stored token only from these on

NUMBER = r"(?:0|[1-9][0-9]*)"
VERSION = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}")


class Stop(Exception):
    """Ends the run with these lines."""

    def __init__(self, *lines: str) -> None:
        super().__init__(*lines)
        self.lines = list(lines)


class Unclear(Exception):
    """A register gave no answer that could be relied on."""


# --- `.github/publish.json`


def one_of_each(pairs: list[tuple[str, object]]) -> dict:
    if len(dict(pairs)) != len(pairs):
        raise Stop(f"{SETTINGS}: duplicate field")
    return dict(pairs)


def no_number(_name: str) -> None:
    raise ValueError("NaN and Infinity are not JSON")


def numbers(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("."))


def is_version(value: object) -> bool:
    return isinstance(value, str) and VERSION.fullmatch(value) is not None


def is_path(value: object) -> bool:
    """A path below the folder it counts from, written in the one way that Git writes it."""
    return isinstance(value, str) and value.isprintable() and all(part not in ("", ".", "..") and not re.search(r"[\\:]", part) for part in value.split("/"))


def is_folder(value: object) -> bool:
    return isinstance(value, str) and value.endswith("/") and is_path(value[:-1])


def is_words(value: object) -> bool:
    return isinstance(value, list) and value != [] and all(isinstance(word, str) and word != "" and word.isprintable() for word in value)


def is_list_of(value: object, valid: Callable[[object], bool]) -> bool:
    return isinstance(value, list) and all(map(valid, value)) and len(set(value)) == len(value)


def is_files(value: object) -> bool:
    return is_list_of(value, is_path) and value != []


def is_name(pattern: str) -> Callable[[object], bool]:
    return lambda value: isinstance(value, str) and re.fullmatch(pattern, value) is not None


FORM: dict[str, Callable[[object], bool]] = {
    "format": lambda value: type(value) is int and value == 1,
    "python": lambda value: is_version(value) and value.startswith("3."),
    "node": lambda value: is_version(value) and numbers(value) >= NODE_LEAST,
    "test": is_words,
    "pypi": lambda value: isinstance(value, dict),
    "npm": lambda value: isinstance(value, dict),
}
PYPI_FORM: dict[str, Callable[[object], bool]] = {
    "name": is_name(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"),
    "path": lambda value: value == "." or is_path(value),
    "package": is_folder,
    "exclude": lambda value: is_list_of(value, lambda each: is_folder(each) or is_path(each)),
    "sdist": is_files,
    "version": is_words,
    "smoke": is_words,
}
NPM_FORM: dict[str, Callable[[object], bool]] = {
    "name": is_name(r"[a-z0-9][a-z0-9._-]*"),
    "path": lambda value: value == "." or is_path(value),
    "files": is_files,
    "version": is_words,
}


def read_settings(content: bytes) -> dict:
    """The settings, if they have exactly the agreed form. No message holds a value of the file."""
    try:
        fields = json.loads(content.decode("utf-8"), object_pairs_hook=one_of_each, parse_constant=no_number)
    except (ValueError, RecursionError):
        raise Stop(f"{SETTINGS}: not valid JSON") from None
    if not isinstance(fields, dict):
        raise Stop(f"{SETTINGS}: not an object")

    def judge(part: dict, form: dict[str, Callable[[object], bool]], above: str) -> None:
        for name in form:
            if name not in part:
                raise Stop(f"{SETTINGS}: missing field: {above}{name}")
        if len(part) != len(form):
            raise Stop(f"{SETTINGS}: unknown field")
        for name, valid in form.items():
            if not valid(part[name]):
                raise Stop(f"{SETTINGS}: invalid value: {above}{name}")

    judge(fields, FORM, "")
    judge(fields["pypi"], PYPI_FORM, "pypi.")
    judge(fields["npm"], NPM_FORM, "npm.")
    package = fields["pypi"]["package"]
    if any(not entry.startswith(package) or entry == package for entry in fields["pypi"]["exclude"]):
        raise Stop(f"{SETTINGS}: invalid value: pypi.exclude")
    return fields


def below(folder: str, path: str) -> str:
    return path if folder == "." else f"{folder}/{path}"


def package_versions(settings: dict, read: Callable[[str], bytes | None]) -> tuple[object, object]:
    """The versions in `pyproject.toml` and `package.json`. Both have to have the names of the settings, and Python the
    line of the interpreter the settings name, so that the oldest supported one is the one that is tested."""
    try:
        project = tomllib.loads(read(below(settings["pypi"]["path"], "pyproject.toml")).decode("utf-8"))["project"]
        package = json.loads(read(below(settings["npm"]["path"], "package.json")).decode("utf-8"))
        names, python = (project.get("name"), package.get("name")), project.get("requires-python")
        versions = project.get("version"), package.get("version")
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        raise Stop("a package file is missing or cannot be read") from None
    if names != (settings["pypi"]["name"], settings["npm"]["name"]):
        raise Stop(f"the names of the packages are not those of {SETTINGS}")
    if python != required_python(settings):
        raise Stop(f"requires-python is not {required_python(settings)}")
    return versions


def required_python(settings: dict) -> str:
    return ">=" + settings["python"].rpartition(".")[0]


# --- Programs and the commit.


def run(what: str, *words: object, cwd: Path | None = None, env: dict | None = None, quiet: bool = False, limit: float | None = None) -> bytes:
    """The standard output of a program that has to end with 0, and with `limit` within these seconds. Its messages go
    into the log, with `quiet` they do not."""
    program = shutil.which(str(words[0]), path=(env or os.environ).get("PATH"))
    if program is None:
        raise Stop(f"{what}: the program was not found")
    sys.stdout.flush()
    try:
        done = subprocess.run([program, *(str(word) for word in words[1:])], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL if quiet else None, timeout=limit)
    except subprocess.TimeoutExpired:
        raise Stop(f"{what}: the program did not end in time") from None
    if done.returncode:
        if not quiet:
            say(done.stdout.decode("utf-8", "replace").rstrip())
        raise Stop(what)
    return done.stdout


def say(text: str) -> None:
    print(text, flush=True)


def git(*words: str) -> str | None:
    """The answer of Git as one line; `None` if it says no."""
    try:
        return run("git", "git", *words, quiet=True).decode("utf-8", "replace").strip()
    except Stop:
        return None


class Commit(NamedTuple):
    """What the packages are made of: one commit of this repository."""

    ident: str
    files: dict[str, str]  # path and object id
    settings: dict
    version: str

    def read(self, path: str) -> bytes:
        if path not in self.files:
            raise Stop(f"the commit does not have {path}")
        return run("git cannot read a file of the commit", "git", "cat-file", "blob", self.files[path])


def load(name: str) -> Commit:
    ident = git("rev-parse", "--verify", f"{name}^{{commit}}")
    if ident is None:
        raise Stop("this is not a commit")
    rows = run("git cannot read the commit", "git", "ls-tree", "-r", "-z", "--full-tree", ident).decode("utf-8").split("\0")[:-1]
    files = {path: head.split()[2] for head, path in (row.split("\t", 1) for row in rows)}
    commit = Commit(ident, files, {}, "")
    if SETTINGS not in files:
        raise Stop(f"{SETTINGS}: missing")
    settings = read_settings(commit.read(SETTINGS))
    versions = package_versions(settings, lambda path: commit.read(path) if path in files else None)
    if versions[0] != versions[1] or not is_version(versions[0]):
        raise Stop("the package files do not both have the version of the tag")
    return commit._replace(settings=settings, version=versions[0])


def hand_over(**values: str) -> None:
    """Results for the later steps and jobs."""
    for name, value in values.items():
        say(f"{name}: {value}")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8", newline="\n") as stream:
            stream.writelines(f"{name}={value}\n" for name, value in values.items())


# --- verify, test and build


def verify(tag: str) -> None:
    if not (tag.startswith("v") and is_version(tag[1:])):
        raise Stop("the tag does not have the form vX.Y.Z")
    header = (git("cat-file", "tag", f"refs/tags/{tag}") or "").split("\n\n")[0].split("\n")
    if header[1:2] != ["type commit"]:
        raise Stop("the tag is not an annotated tag of a commit")
    ident = header[0].removeprefix("object ")
    if git("merge-base", "--is-ancestor", ident, "refs/remotes/origin/main") is None:
        raise Stop("the commit of the tag is not in main")
    commit = load(ident)
    if commit.version != tag[1:]:
        raise Stop("the package files do not both have the version of the tag")
    hand_over(commit=commit.ident, version=commit.version, python=commit.settings["python"], node=commit.settings["node"])


def test() -> None:
    words = load("HEAD").settings["test"]
    env = os.environ | {"UV_PYTHON": sys.executable}  # the interpreter that runs this program
    program = shutil.which(words[0])
    if program is None:
        raise Stop("test: the program was not found")
    sys.stdout.flush()
    if subprocess.run([program, *words[1:]], env=env, stdin=subprocess.DEVNULL).returncode:
        raise Stop("test: the command failed")


def build(folder: Path) -> None:
    commit, target = load("HEAD"), folder.resolve()
    if target.exists():
        raise Stop("build: the folder for the packages is there already")
    given = re.match(rf"{VERSION.pattern}", run("build: npm failed", "npm", "--version").decode("utf-8", "replace"))
    if given is None or numbers(given[0]) < NPM_LEAST:
        raise Stop(f"build: npm is older than {'.'.join(map(str, NPM_LEAST))}")
    target.mkdir(parents=True)
    say(run("build: uv failed", "uv", "build", "--python", sys.executable, "--out-dir", target, commit.settings["pypi"]["path"]).decode("utf-8", "replace"))
    (target / ".gitignore").unlink(missing_ok=True)  # uv lays it there
    say(run("build: npm failed", "npm", "pack", "--pack-destination", target, cwd=Path(commit.settings["npm"]["path"])).decode("utf-8", "replace"))


# --- inspect


class Names(NamedTuple):
    """The names of the three packages and of the folders in them."""

    wheel: str
    sdist: str
    npm: str
    info: str
    root: str

    def of(self, register: str) -> tuple[str, ...]:
        return (self.wheel, self.sdist) if register == "pypi" else (self.npm,)


def names_of(commit: Commit) -> Names:
    plain = re.sub(r"[-_.]+", "_", commit.settings["pypi"]["name"]).lower() + "-" + commit.version
    npm = f"{commit.settings['npm']['name']}-{commit.version}.tgz"
    return Names(f"{plain}-py3-none-any.whl", f"{plain}.tar.gz", npm, f"{plain}.dist-info", plain)


KINDS = ("wheel", "source distribution", "npm package")


def package_files(commit: Commit) -> dict[str, bytes]:
    """The files of the Python package, by their path in it."""
    pypi = commit.settings["pypi"]
    front = below(pypi["path"], "x")[:-1]

    def taken(path: str) -> bool:
        return path.startswith(pypi["package"]) and not any(path == each or each.endswith("/") and path.startswith(each) for each in pypi["exclude"])

    found = [path.removeprefix(front) for path in commit.files if path.startswith(front) and taken(path.removeprefix(front))]
    if not found:
        raise Stop(f"no file of the commit lies under {pypi['package']}")
    return {path: commit.read(front + path) for path in found}


def zip_entries(content: bytes) -> Iterator[tuple[str, bytes | None]]:
    with zipfile.ZipFile(io.BytesIO(content)) as packed:
        for each in packed.infolist():
            yield each.filename, packed.read(each)


def tar_entries(content: bytes) -> Iterator[tuple[str, bytes | None]]:
    """`None` stands for what is no plain file."""
    with tarfile.open(fileobj=io.BytesIO(content), mode="r:gz") as packed:
        for each in packed:
            yield each.name, packed.extractfile(each).read() if each.isreg() else None


def compared(kind: str, entries: Callable[[bytes], Iterator[tuple[str, bytes | None]]], content: bytes, wanted: dict[str, bytes],
             made: Iterable[str] = ()) -> tuple[dict[str, bytes], list[str]]:
    """The files of a package, and every difference to those of the commit. `made` are those that the build makes."""
    try:
        rows = list(entries(content))
    except (tarfile.TarError, zipfile.BadZipFile, OSError, EOFError, ValueError, RuntimeError, NotImplementedError):
        return {}, [f"{kind}: cannot be read"]
    found = dict(rows)
    problems = [f"{kind}: the same name twice"] if len(found) != len(rows) else []
    problems += [f"{kind}: not a plain file: {name}" for name, data in found.items() if data is None]
    problems += [f"{kind}: missing: {name}" for name in sorted({*wanted, *made} - {*found})]
    problems += [f"{kind}: not expected: {name}" for name in sorted({*found} - {*wanted, *made}) if found[name] is not None]
    problems += [f"{kind}: differs from the commit: {name}" for name in sorted({*wanted} & {*found}) if found[name] != wanted[name]]
    return found, problems


def about_problem(kind: str, commit: Commit, found: dict[str, bytes], path: str) -> list[str]:
    fields = email.message_from_bytes(found.get(path) or b"")
    given = [fields.get_all(name) for name in ("Name", "Version", "Requires-Python")]
    if given == [[commit.settings["pypi"]["name"]], [commit.version], [required_python(commit.settings)]]:
        return []
    return [f"{kind}: {path} does not have the name, version and Python of the commit"]


def inspect(folder: Path) -> None:
    commit = load("HEAD")
    names = names_of(commit)
    packages = {names.wheel, names.sdist, names.npm}
    there = {path.name for path in folder.iterdir()}
    problems = [f"packages: missing: {name}" for name in sorted(packages - there)] + [f"packages: not expected: {name}" for name in sorted(there - packages)]
    if problems:
        raise Stop(*problems)
    contents = {name: (folder / name).read_bytes() for name in sorted(packages)}
    pypi, npm, plain = commit.settings["pypi"], commit.settings["npm"], package_files(commit)

    about, facts = f"{names.info}/METADATA", f"{names.root}/PKG-INFO"
    wheel = plain | {f"{names.info}/licenses/LICENSE": commit.read(below(pypi["path"], "LICENSE"))}
    found, problems = compared(KINDS[0], zip_entries, contents[names.wheel], wheel, (about, f"{names.info}/WHEEL", f"{names.info}/RECORD"))
    problems += about_problem(KINDS[0], commit, found, about) if about in found else []

    source = plain | {path: commit.read(below(pypi["path"], path)) for path in pypi["sdist"]}
    found, more = compared(KINDS[1], tar_entries, contents[names.sdist], {f"{names.root}/{path}": data for path, data in source.items()}, (facts,))
    problems += more + (about_problem(KINDS[1], commit, found, facts) if facts in found else [])

    files = {f"package/{path}": commit.read(below(npm["path"], path)) for path in npm["files"]}
    problems += compared(KINDS[2], tar_entries, contents[names.npm], files)[1]
    if problems:
        raise Stop(*problems)
    hand_over(sums=json.dumps({name: hashlib.sha256(content).hexdigest() for name, content in contents.items()}, separators=(",", ":")))


# --- try: every package on its own, in a new folder outside of the repository


def clean_environment(first: Path | None = None) -> dict[str, str]:
    env = {name: value for name, value in os.environ.items() if name.upper() not in ("PYTHONPATH", "PYTHONHOME", "VIRTUAL_ENV", "NODE_PATH")}
    path = next((name for name in env if name.upper() == "PATH"), "PATH")
    return env if first is None else env | {path: f"{first}{os.pathsep}{env.get(path, '')}"}


def called(kind: str, commit: Commit, words: dict, folder: Path, env: dict[str, str]) -> None:
    """The version and, where there is one, the smoke test of an installed package."""
    given = run(f"{kind}: the version command failed", *words["version"], cwd=folder, env=env).decode("utf-8", "replace")
    if given not in (commit.version, f"{commit.version}\n", f"{commit.version}\r\n"):
        raise Stop(f"{kind}: the version command does not give {commit.version}")
    if "smoke" in words:
        run(f"{kind}: the smoke test failed", *words["smoke"], cwd=folder, env=env)
    say(f"{kind}: installed, version {commit.version}")


@contextlib.contextmanager
def new_folder() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="package-", ignore_cleanup_errors=True) as folder:
        yield Path(folder).resolve()


def try_python(kind: str, commit: Commit, *what: str) -> None:
    with new_folder() as folder:
        run(f"{kind}: no environment", sys.executable, "-m", "venv", folder / "env", env=clean_environment())
        programs = folder / "env" / ("Scripts" if os.name == "nt" else "bin")
        work = folder / "work"
        work.mkdir()
        env = clean_environment(programs)
        run(f"{kind}: cannot be installed", "python", "-m", "pip", "install", "--quiet", "--no-cache-dir", "--disable-pip-version-check", *what, cwd=work, env=env)
        called(kind, commit, commit.settings["pypi"], work, env)


def npm_words(folder: Path) -> tuple[str, ...]:
    return "--registry", f"{NPM}/", "--cache", str(folder / "cache"), "--no-audit", "--no-fund", "--no-update-notifier"


def try_npm(commit: Commit, what: str) -> None:
    kind = KINDS[2]
    with new_folder() as folder:
        work = folder / "work"
        work.mkdir()
        (work / "package.json").write_text('{"private": true}\n', encoding="utf-8")  # npm installs here and not in a folder above
        env = clean_environment()
        run(f"{kind}: cannot be installed", "npm", "install", *npm_words(folder), what, cwd=work, env=env)
        called(kind, commit, commit.settings["npm"], work, env)


def try_packages(folder: Path) -> None:
    commit = load("HEAD")
    names = names_of(commit)
    try_python(KINDS[0], commit, str((folder / names.wheel).resolve()))
    try_python(KINDS[1], commit, str((folder / names.sdist).resolve()))
    try_npm(commit, str((folder / names.npm).resolve()))


# --- pending and confirm: what a register has


def fetch(address: str, accept: str = "application/json") -> bytes | None:
    """The answer of a register. `None` only stands for its answer that this is not there."""
    request = urllib.request.Request(address, headers={"User-Agent": "release-packages", "Accept": accept, "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(request, timeout=ANSWER) as answer:
            if answer.status != 200:
                raise Unclear
            return answer.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise Unclear from None
    except (OSError, http.client.HTTPException, ValueError):
        raise Unclear from None


def read_answer(content: bytes) -> object:
    """The JSON of an answer. A field that stands twice makes it a ValueError, because it could be read in two ways."""

    def each_once(pairs: list[tuple[str, object]]) -> dict:
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate field")
        return dict(pairs)

    try:
        return json.loads(content, object_pairs_hook=each_once, parse_constant=no_number)
    except RecursionError:
        raise ValueError("nested too deep") from None


def plain_name(name: str) -> str:
    """The one spelling that PyPI compares names in."""
    return re.sub(r"[-_.]+", "-", name).lower()


def about(register: str, name: str, version: str) -> dict | None:
    """What the register says about exactly this version; `None` if it does not have it."""
    answer = fetch(f"{PYPI}/{name}/{version}/json" if register == "pypi" else f"{NPM}/{name}/{version}")
    if answer is None:
        return None
    try:
        fields = read_answer(answer)
        given = fields["info"] if register == "pypi" else fields
        same = plain_name(given["name"]) == plain_name(name) if register == "pypi" else given["name"] == name
        if same and given["version"] == version:
            return fields
    except (KeyError, TypeError, ValueError):
        pass
    raise Unclear


def on_pypi(name: str, version: str) -> dict[str, str]:
    """The files of this version with their SHA-256; none if the version is not there."""
    fields = about("pypi", name, version)
    if fields is None:
        return {}
    try:
        if not isinstance(fields["urls"], list):  # an empty object would look like a version without files
            raise Unclear
        rows = [(each["filename"], each["digests"]["sha256"]) for each in fields["urls"]]
    except (KeyError, TypeError):
        raise Unclear from None
    if not all(isinstance(file, str) and file and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) for file, digest in rows):
        raise Unclear
    if len(dict(rows)) != len(rows):
        raise Unclear
    return dict(rows)


def on_npm(name: str, version: str) -> dict[str, str]:
    """The one file of this version. npm names no SHA-256, so the file is fetched."""
    fields = about("npm", name, version)
    if fields is None:
        return {}
    try:
        address = fields["dist"]["tarball"]
    except (KeyError, TypeError):
        raise Unclear from None
    front = f"{NPM}/{name}/-/"
    if not isinstance(address, str) or not address.startswith(front):
        raise Unclear
    content = fetch(address)
    if content is None:
        raise Unclear
    return {address.removeprefix(front): hashlib.sha256(content).hexdigest()}


REGISTERS: dict[str, Callable[[str, str], dict[str, str]]] = {"pypi": on_pypi, "npm": on_npm}


def missing_in(register: str, commit: Commit, sums: dict[str, str]) -> list[str]:
    """The files of this version that the register does not have yet. One with another content, or one more, ends the run."""
    wanted = {name: sums[name] for name in names_of(commit).of(register)}
    there = REGISTERS[register](commit.settings[register]["name"], commit.version)
    for name in there:
        if name not in wanted:
            raise Stop(f"{register}: the register holds another file of this version, the version is used up")
        if there[name] != wanted[name]:
            raise Stop(f"{register}: the register holds this file with another content, the version is used up: {name}")
    return [name for name in wanted if name not in there]


def inspected_sums(commit: Commit) -> dict[str, str]:
    """The result of `inspect`: exactly the three packages of this version, each with its SHA-256."""
    names = names_of(commit)
    try:
        sums = json.loads(os.environ.get("SUMS", ""))
        if {*sums} == {names.wheel, names.sdist, names.npm} and all(re.fullmatch(r"[0-9a-f]{64}", value) for value in sums.values()):
            return sums
    except (AttributeError, TypeError, ValueError, RecursionError):
        pass
    raise Stop("the packages are not those that were inspected")


def pending(register: str, folder: Path, out: Path) -> None:
    commit = load("HEAD")
    sums = inspected_sums(commit)
    if out.exists():
        raise Stop("pending: the folder for the upload is there already")
    contents = {path.name: path.read_bytes() for path in folder.iterdir()}
    if {name: hashlib.sha256(content).hexdigest() for name, content in contents.items()} != sums:
        raise Stop("the packages are not those that were inspected")
    try:
        missing = missing_in(register, commit, sums)
    except Unclear:
        raise Stop(f"{register}: the register does not give a clear answer, nothing was uploaded") from None
    out.mkdir(parents=True)
    for name in missing:
        (out / name).write_bytes(contents[name])
        say(f"{register}: to upload: {name}")
    hand_over(upload="true" if missing else "false")


def is_listed(register: str, commit: Commit) -> bool:
    """Whether npm gives this version to a user who names none, or PyPI lists both files of it for installation."""
    name = commit.settings[register]["name"]
    if register == "npm":
        with new_folder() as folder:
            try:
                given = run("npm view", "npm", "view", *npm_words(folder), name, "version", cwd=folder, env=clean_environment(), quiet=True, limit=ANSWER)
            except Stop:
                return False
            return given.decode("utf-8", "replace").strip() == commit.version
    answer = fetch(f"{SIMPLE}/{plain_name(name)}/", "application/vnd.pypi.simple.v1+json")
    try:
        listed = {each["filename"] for each in read_answer(answer or b"")["files"]}
    except (KeyError, TypeError, ValueError):
        raise Unclear from None
    return listed.issuperset(names_of(commit).of(register))


def is_there(register: str, commit: Commit, sums: dict[str, str], until: float) -> bool:
    """Whether the register has the version and lists it, answered before the wait ends. A question that is still open then
    is given up: it runs beside the program and ends with it."""
    given: list[bool | Exception] = []

    def ask() -> None:
        try:
            given.append(not missing_in(register, commit, sums) and is_listed(register, commit))
        except Exception as error:  # belongs to the one who waits
            given.append(error)

    asked = threading.Thread(target=ask, daemon=True)
    asked.start()
    asked.join(max(0.0, until - time.monotonic()))
    if given and isinstance(given[0], Exception):
        raise given[0]
    return given == [True] and time.monotonic() <= until


def confirm() -> None:
    """Both registers share one wait. An answer that comes after its end does not count, and none is waited for."""
    commit = load("HEAD")
    sums = inspected_sums(commit)
    until = time.monotonic() + WAIT
    for register in REGISTERS:
        while True:
            with contextlib.suppress(Unclear):
                if is_there(register, commit, sums, until):
                    break
            if time.monotonic() + PAUSE >= until:
                raise Stop(f"{register}: the version did not appear in time")
            time.sleep(PAUSE)
        say(f"{register}: version {commit.version} is there, with the content that was inspected")
    python, npm = commit.settings["pypi"]["name"], commit.settings["npm"]["name"]
    try_python(KINDS[0], commit, "--only-binary", ":all:", "--index-url", f"{SIMPLE}/", f"{python}=={commit.version}")
    try_npm(commit, f"{npm}@{commit.version}")


def main(words: list[str]) -> int:
    parser = argparse.ArgumentParser(description="The steps of the workflow that publishes this project.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verify").add_argument("tag")
    commands.add_parser("test")
    for name in ("build", "inspect", "try"):
        commands.add_parser(name).add_argument("folder", type=Path)
    asked = commands.add_parser("pending")
    asked.add_argument("register", choices=tuple(REGISTERS))
    asked.add_argument("folder", type=Path)
    asked.add_argument("out", type=Path)
    commands.add_parser("confirm")
    given = vars(parser.parse_args(words))
    steps = {"verify": verify, "test": test, "build": build, "inspect": inspect, "try": try_packages, "pending": pending, "confirm": confirm}
    try:
        steps[given.pop("command")](**given)
    except Stop as stop:
        sys.stdout.flush()
        print("".join(f"error: {line}\n" for line in stop.lines), end="", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
