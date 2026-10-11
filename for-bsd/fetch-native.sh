#!/bin/sh
# Alternative to rebuild-native.sh: download prebuilt .node files instead of building.
# Run inside vscode-server-linux-x64.
REPO=${SSH_VSCODE_NATIVE_REPO:-ge9-2/vscode-freebsd-binaries}
commit=$(node -p "require('./product.json').commit")
abi=$(node -p "process.versions.node.split('.')[0]")
curl -fsSL "https://github.com/$REPO/releases/download/vscode-$commit/native-freebsd-node$abi.tar.gz" |
  tar xzf - -C node_modules --exclude versions.txt
