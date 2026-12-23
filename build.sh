#!/bin/sh
# Build the compiled bit-write core (no make needed).
set -e
cd "$(dirname "$0")"
CC=${CC:-gcc}
$CC -O3 -march=native -Wall -Wextra -o quickbit_bench src/quickbit_bench.c -lm
$CC -O3 -march=native -shared -fPIC -DQB_LIB -o libquickbit.so src/quickbit_bench.c
echo "built quickbit_bench and libquickbit.so"
