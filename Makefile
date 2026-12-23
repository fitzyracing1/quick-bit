CC ?= gcc
CFLAGS ?= -O3 -march=native -Wall -Wextra

.PHONY: all build bench demo test clean

all: build

build: quickbit_bench libquickbit.so

quickbit_bench: src/quickbit_bench.c
	$(CC) $(CFLAGS) -o $@ $< -lm

libquickbit.so: src/quickbit_bench.c
	$(CC) $(CFLAGS) -shared -fPIC -DQB_LIB -o $@ $<

bench: build
	python3 -m quickbit bench

demo: build
	python3 -m quickbit demo

test: build
	python3 -m unittest discover -s tests -v

clean:
	rm -f quickbit_bench libquickbit.so
