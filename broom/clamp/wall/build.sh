#!/bin/sh
# Makes the Python gRPC code for the wall from OpenShell's proto files. Needs a Python with grpcio-tools:
#   python3 -m venv ~/clamp-wall/venv && ~/clamp-wall/venv/bin/pip install grpcio grpcio-tools
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
PY=${PY:-$HOME/clamp-wall/venv/bin/python}
mkdir -p "$HERE/_gen"
"$PY" -m grpc_tools.protoc -I "$HERE/proto" --python_out="$HERE/_gen" --grpc_python_out="$HERE/_gen" \
  "$HERE/proto/extension.proto" "$HERE/proto/supervisor_middleware.proto"
echo "built: $HERE/_gen"
