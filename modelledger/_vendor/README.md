# Vendored house modules

Unchanged copies of two modules of the repository HouseRepo. The package needs them and carries them here, so it
runs without that repository.

| File here | Source path in HouseRepo | Git object id |
|---|---|---|
| `prozesssperre.py` | `scripts/prozesssperre.py` | `6845e855118dbbf863d195e577ccacceaf5f7407` |
| `sicheres_loeschen.py` | `scripts/sicheres_loeschen.py` | `d9152b061bb85d37c2989e9ee9cff57f2e4486a6` |

Source commit Q in the repository HouseRepo: `c76506ede6cb467a9754694384b45fae413ea171`.

These files are never changed here. A new version of a house module comes only as a new copy with new object
ids, and `modelledger/tests/test_vendor.py` is updated with them.
