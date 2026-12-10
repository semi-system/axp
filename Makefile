FASM  ?= fasm
LD    ?= ld
BUILD := build
RT    := runtime/arch/x86_64
T     := tests/layer1
INTERP := /lib64/ld-linux-x86-64.so.2

SPEC := $(wildcard spec/*.inc)
BYTECODE := $(BUILD)/hello.axbc $(BUILD)/fib.axbc $(BUILD)/fiber.axbc $(BUILD)/jit.axbc
EXE_LDFLAGS = -z noexecstack -dynamic-linker $(INTERP) -rpath '$$ORIGIN'

.PHONY: all test clean

all: $(BUILD)/libaxp.so $(BUILD)/axp-runner $(BUILD)/libffitest.so \
     $(BUILD)/native-fiber $(BYTECODE)

$(BUILD):
	mkdir -p $@

$(BUILD)/core.o: $(RT)/core.asm $(wildcard $(RT)/*.inc) $(SPEC) | $(BUILD)
	$(FASM) $< $@

$(BUILD)/libaxp.so: $(BUILD)/core.o
	$(LD) -shared -Bsymbolic -z noexecstack -z text -soname libaxp.so -o $@ $<

$(BUILD)/%.o: $(T)/%.asm $(SPEC) | $(BUILD)
	$(FASM) $< $@

$(BUILD)/axp-runner: $(BUILD)/runner.o $(BUILD)/libaxp.so
	$(LD) $(EXE_LDFLAGS) -o $@ $< -L$(BUILD) -laxp

$(BUILD)/native-fiber: $(BUILD)/test_native_fiber.o $(BUILD)/libaxp.so
	$(LD) $(EXE_LDFLAGS) -o $@ $< -L$(BUILD) -laxp

$(BUILD)/libffitest.so: $(BUILD)/ffitest.o
	$(LD) -shared -z noexecstack -o $@ $<

$(BUILD)/%.axbc: $(T)/test_%.asm $(SPEC) | $(BUILD)
	$(FASM) $< $@

# $(call expect,<file.axbc>,<stdout mong đợi>)
define expect
	@out="$$($(BUILD)/axp-runner $(BUILD)/$(1))"; rc=$$?; \
	  test $$rc -eq 0 && test "$$out" = "$(2)" \
	  && echo "PASS $(1)" || { echo "FAIL $(1) (rc=$$rc, out=$$out)"; exit 1; }
endef

test: all
	$(call expect,hello.axbc,Hello from AXP!)
	$(call expect,fib.axbc,fib(30) = 832040 OK)
	$(call expect,fiber.axbc,)
	$(call expect,jit.axbc,JIT code cache OK)
	@$(BUILD)/native-fiber && echo "PASS native fiber"
	@printf 'XXXX' | cat - $(BUILD)/hello.axbc > $(BUILD)/bad_magic.axbc; \
	  $(BUILD)/axp-runner $(BUILD)/bad_magic.axbc 2>/dev/null; rc=$$?; \
	  test $$rc -eq 70 && echo "PASS bad magic" || { echo "FAIL bad magic (rc=$$rc)"; exit 1; }
	@head -c 40 $(BUILD)/hello.axbc > $(BUILD)/truncated.axbc; \
	  $(BUILD)/axp-runner $(BUILD)/truncated.axbc 2>/dev/null; rc=$$?; \
	  test $$rc -eq 70 && echo "PASS truncated" || { echo "FAIL truncated (rc=$$rc)"; exit 1; }
	@! readelf -d $(BUILD)/libaxp.so | grep -q NEEDED && echo "PASS no libc"
	@python3 -I $(T)/test_vm.py $(BUILD)

clean:
	rm -rf $(BUILD)
