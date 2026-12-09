# Installs what BoringSSL needs inside the container that builds a Linux wheel.
# Sourced rather than run, because the build has to see the variables.
#
# The bindings are generated with libclang. The manylinux images have none
# recent enough, so it comes from PyPI. That one lacks the compiler's own
# headers, which GCC's stand in for.
if command -v yum > /dev/null; then
  /opt/python/cp312-cp312/bin/python -m pip install --target /opt/libclang libclang==18.1.1
  export LIBCLANG_PATH=/opt/libclang/clang/native
  BINDGEN_EXTRA_CLANG_ARGS="-I$(gcc -print-file-name=include)"
else
  # The musllinux wheels are cross-compiled in maturin-action's
  # rust-musl-cross images, which are Ubuntu, not Alpine.
  apt-get update
  apt-get install -y clang libclang-dev cmake git
  BINDGEN_EXTRA_CLANG_ARGS="--sysroot=$("${TARGET_CC}" -print-sysroot)"
fi
export BINDGEN_EXTRA_CLANG_ARGS
