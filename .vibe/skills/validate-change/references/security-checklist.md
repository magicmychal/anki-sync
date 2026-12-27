# Security checklist

Run during validate-change, with the diff in front of you. Every line gets
a verdict with evidence.

## No secrets in the diff

- [ ] `git diff <base>...HEAD` contains no API keys, bearer tokens,
      passwords, or private URLs.
- [ ] `config.json` changes, if any, contain only placeholder/default
      values — never real tokens.
- [ ] New config values, if any, are documented in the README and have
      sane defaults in `config.json`.

## Token handling

- [ ] The bearer token is never written to logs (check `sync.py` and
      `dialog.py` for `print()` / logging calls that might expose it).
- [ ] The token is never included in error messages shown to the user.
- [ ] The token is stored only in Anki's add-on config (via
      `mw.addonManager.writeConfig`), not in any file the add-on creates.

## Network security

- [ ] All server communication uses HTTPS (the `serverUrl` config value
      should default to an `https://` URL).
- [ ] Server responses are validated before use (JSON parsing errors
      handled, expected fields checked).
- [ ] No `verify=False` or equivalent SSL verification bypass.

## Dependencies

- [ ] `git diff <base>...HEAD` adds no new Python package dependencies
      without the human's explicit approval (cite where it was approved).
- [ ] Any new dependency is compatible with Anki's bundled Python version
      and license-compatible with bundling in an .ankiaddon.

## Anki API safety

- [ ] Only public/documented Anki APIs are used (no private `_` modules).
- [ ] Collection mutations happen inside proper Anki operations (not raw
      SQL against the collection database).
- [ ] Background threads properly use Anki's task/progress APIs, not raw
      Qt threading that could corrupt the collection.
