FASM  ?= fasm
LD    ?= ld
BUILD := build
RT    := runtime/arch/x86_64
INTERP := /lib64/ld-linux-x86-64.so.2

SPEC := $(wildcard spec/*.inc)

.PHONY: all test clean

all: $(BUILD)/libaxp.so $(BUILD)/axp-runner $(BUILD)/hello.axbc

$(BUILD):
	mkdir -p $@

$(BUILD)/core.o: $(RT)/core.asm $(wildcard $(RT)/*.inc) $(SPEC) | $(BUILD)
	$(FASM) $< $@

$(BUILD)/libaxp.so: $(BUILD)/core.o
	$(LD) -shared -Bsymbolic -z noexecstack -z text -soname libaxp.so -o $@ $<

$(BUILD)/runner.o: tests/layer1/runner.asm $(SPEC) | $(BUILD)
	$(FASM) $< $@

$(BUILD)/axp-runner: $(BUILD)/runner.o $(BUILD)/libaxp.so
	$(LD) -z noexecstack -dynamic-linker $(INTERP) -rpath '$$ORIGIN' -o $@ $< -L$(BUILD) -laxp

$(BUILD)/hello.axbc: tests/layer1/test_hello.asm $(SPEC) | $(BUILD)
	$(FASM) $< $@

test: all
	@out="$$($(BUILD)/axp-runner $(BUILD)/hello.axbc)"; rc=$$?; \
	  test $$rc -eq 0 && test "$$out" = "Hello from AXP!" \
	  && echo "PASS hello" || { echo "FAIL hello (rc=$$rc, out=$$out)"; exit 1; }
	@printf 'XXXX' | cat - $(BUILD)/hello.axbc > $(BUILD)/bad_magic.axbc; \
	  $(BUILD)/axp-runner $(BUILD)/bad_magic.axbc 2>/dev/null; rc=$$?; \
	  test $$rc -eq 70 && echo "PASS bad magic" || { echo "FAIL bad magic (rc=$$rc)"; exit 1; }
	@head -c 40 $(BUILD)/hello.axbc > $(BUILD)/truncated.axbc; \
	  $(BUILD)/axp-runner $(BUILD)/truncated.axbc 2>/dev/null; rc=$$?; \
	  test $$rc -eq 70 && echo "PASS truncated" || { echo "FAIL truncated (rc=$$rc)"; exit 1; }
	@! readelf -d $(BUILD)/libaxp.so | grep -q NEEDED && echo "PASS no libc"
	@python3 -I tests/layer1/test_edges.py $(BUILD)/axp-runner

clean:
	rm -rf $(BUILD)
