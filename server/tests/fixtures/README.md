`archives.json` contains base64 archives generated only from synthetic test data:

- `measurements`: two CAR files, a nested directory and a Cyrillic filename; coordinates deliberately match.
- `points`: GDDF v1 and an attachment.
- `encrypted`: an archive with encrypted headers (test password `fixture-password`).
- `oversized`: a highly compressed file exceeding the 24 MiB expansion limit.
- `traversal.7z`: a filename containing `../`.

Tests read the committed samples and do not require external programs. Regenerate with `python tests/fixtures/generate_archives.py` from `server/`, with 7-Zip and the WinRAR `rar` command installed. The generator writes and cleans only a checked temporary directory beneath `server/.local/`.
