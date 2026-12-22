#!/usr/bin/env sh
# Builds the VirtualDJ plugin DLL with MinGW-w64 (Linux, WSL or MSYS2) into mcpdj/vdj_plugin_bin/.
set -e
cd "$(dirname "$0")"
x86_64-w64-mingw32-g++ -std=c++17 -O2 -Wall -Wno-delete-non-virtual-dtor -shared -static \
  -o ../mcpdj/vdj_plugin_bin/MCPBridgeVDJ.dll mcp_bridge_vdj.cpp -lws2_32
x86_64-w64-mingw32-strip ../mcpdj/vdj_plugin_bin/MCPBridgeVDJ.dll
echo "built ../mcpdj/vdj_plugin_bin/MCPBridgeVDJ.dll"
