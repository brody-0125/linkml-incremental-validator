set -eu
cd examples
linkml validate --config people.yaml ../tests/public/tutdata.yaml
linkml validate --config books.yaml ../tests/public/book01.yaml
linkml validate --config books.yaml ../tests/public/book02.yaml
linkml validate --config snapshot.yaml sample.json
python demo.py
