<img src="docs/assets/banner.svg" width="100%" alt="ModelLedger banner">

# ModelLedger

Records and measures AI review runs.

MIT licensed, Python, on PyPI as `vis-modelledger`.

ModelLedger will record AI review runs and measure them: what each reviewer finds, how
much of it holds (precision and recall), and what the run costs in tokens. The ledger is
meant to answer one question with numbers: what does a review by a second model add?

## Status

Version 0.0.1, an early release. The package installs and reports its version; the working
parts arrive with the next releases.

## Install

```bash
pip install vis-modelledger
```

The distribution is named `vis-modelledger`, the import name is `modelledger`.

```python
import modelledger

print(modelledger.__version__)
```

## Related

ModelLedger belongs to a family of small tools by VISCONSULT:

- [ModelRoom](https://github.com/jm-vis/modelroom): which local model packages fit your machine.
- [ModelQuorum](https://github.com/jm-vis/modelquorum): let your AI coding tools consult each other.

## License

MIT, see `LICENSE`.
