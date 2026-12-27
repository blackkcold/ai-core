#!/bin/sh
# Run via sh on Linux x86_64 in a disposable directory. Local experiments only.
set -eu
umask 077
src=$(cd "$(dirname "$0")" && pwd)
wheel=blackkcold_ai_core-1.14.1-py3-none-any.whl
echo "b43de13a0adcc56c22319515a6deac0705fae97758596f9b7d911b24367691b9  $wheel" | sha256sum -c -
test "$(uname -sm)" = "Linux x86_64"
mkdir build-env installed
/usr/bin/python3 -I -m venv --without-pip build-env
py=build-env/bin/python
python -m pip --python "$py" install --only-binary=:all: --require-hashes -r "$src/build.txt"
python -m pip --python "$py" install --no-index --no-deps "$wheel"
"$py" -I -m venv --without-pip installed
python -m pip --python installed/bin/python install --no-index --no-deps "$wheel"
cp "$src/entry.py" .
cp build-env/lib/python*/site-packages/blackkcold_ai_core-*.dist-info/licenses/LICENSE .
for mode in onedir onefile
do
    env -i PATH=/usr/bin:/bin HOME="$PWD" PYTHONHASHSEED=0 "$py" -s -P -m PyInstaller --noupx --exclude-module readline --log-level WARN --"$mode" --name local-chat \
        --python-option 'X utf8' --collect-data aicore --distpath "$mode" --workpath "$mode-work" entry.py
    cp LICENSE "$mode/"
    test -s "$mode-work/local-chat/Analysis-00.toc"
    if grep -q "libreadline\.so" "$mode-work/local-chat/Analysis-00.toc"; then exit 1; fi
    find "$mode" -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > "$mode.sha256"
done
