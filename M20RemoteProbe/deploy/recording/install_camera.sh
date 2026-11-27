#!/usr/bin/env bash
# Ubuntu 20.04 x86_64 / Python 3.8. Optional argument: pre-downloaded artifacts directory.
set -eu
cache=${1:-"$HOME/M20_TELEOP_SYSTEM/installers/camera"}
prefix=${M20_CAMERA_PREFIX:-"$HOME/M20_TELEOP_SYSTEM/runtime/camera"}
mkdir -p "$cache" "$prefix"
sdk=librealsense-2.50.0.tar.gz
pybind=pybind11-2.6.2.tar.gz
wheel=av-12.3.0-cp38-cp38-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
cd "$cache"
cache=$PWD
if [[ ! -f "$sdk" ]]; then
    curl --fail --location --retry 2 https://codeload.github.com/realsenseai/librealsense/tar.gz/refs/tags/v2.50.0 -o "$sdk.part"
    mv "$sdk.part" "$sdk"
fi
if [[ ! -f "$pybind" ]]; then
    curl --fail --location --retry 2 https://codeload.github.com/pybind/pybind11/tar.gz/8de7772cc72daca8e947b79b83fea46214931604 -o "$pybind.part"
    mv "$pybind.part" "$pybind"
fi
if [[ ! -f "$wheel" ]]; then
    /usr/bin/python3 -m pip download --no-deps --only-binary=:all: --dest "$cache" av==12.3.0
fi
sha256sum -c <<CHECKSUMS
cafeb2ed1efe5f42c4bd874296ce2860c7eebd15a9ce771f94580e0d0622098d  $sdk
53cd43ce8ade975225c2fd99325c2d3e42190b317fcabd6e13c6406972427bd0  $pybind
f1a6512a12ace56d17ffb8a4909db724e2b6cc968ab8370ae75e7743387e86d1  $wheel
CHECKSUMS
/usr/bin/python3 -m venv --system-site-packages "$prefix/venv"
"$prefix/venv/bin/python" -m pip install --no-index --no-deps "$cache/$wheel"
src="$cache/source-2.50.0"
build="$cache/build-2.50.0"
# A copied CMake build tree embeds its original absolute paths. Keep that
# historical tree, but never reuse it after relocation or borrow its old source.
if [[ -f "$build/CMakeCache.txt" ]] &&
   { ! grep -Fxq "CMAKE_HOME_DIRECTORY:INTERNAL=$src" "$build/CMakeCache.txt" ||
     ! grep -Fxq "CMAKE_CACHEFILE_DIR:INTERNAL=$build" "$build/CMakeCache.txt"; }; then
    old_build=$(mktemp -d "$cache/relocated-build-XXXXXXXX")
    mv "$build" "$old_build/build-2.50.0"
    echo "保留迁移前 CMake 构建树：$old_build；将从专用目录重新构建。"
fi
mkdir -p "$src" "$build/third-party/pybind11"
tar -xzf "$sdk" --strip-components=1 -C "$src"
tar -xzf "$pybind" --strip-components=1 -C "$build/third-party/pybind11"
# Replace upstream's configure-time Git clone with the same verified local source.
sed -i '/^configure_file(.*third-party\/pybind11/,/^# Add pybind11 makefile/d' "$src/wrappers/python/CMakeLists.txt"
site=$("$prefix/venv/bin/python" -c 'import sysconfig; print(sysconfig.get_path("platlib"))')
cmake -S "$src" -B "$build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$prefix/sdk" \
    -DCMAKE_INSTALL_RPATH="$prefix/sdk/lib" -DPYTHON_INSTALL_DIR="$site" \
    -DFORCE_RSUSB_BACKEND=ON -DBUILD_PYTHON_BINDINGS=ON -DBUILD_EXAMPLES=OFF \
    -DBUILD_GRAPHICAL_EXAMPLES=OFF -DBUILD_GLSL_EXTENSIONS=OFF -DBUILD_TOOLS=OFF \
    -DBUILD_WITH_TM2=OFF -DIMPORT_DEPTH_CAM_FW=OFF -DCHECK_FOR_UPDATES=OFF \
    -DPYTHON_EXECUTABLE=/usr/bin/python3 -DPython_EXECUTABLE=/usr/bin/python3
nice -n 15 cmake --build "$build" --parallel "${M20_CAMERA_BUILD_JOBS:-3}"
cmake --install "$build"
"$prefix/venv/bin/python" -c 'import av,cv2,pyrealsense2 as rs;print("camera runtime:",av.__version__,cv2.__version__,rs.context)'
