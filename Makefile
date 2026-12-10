# make [test]                  build/test for the host architecture
# make bytecode                .axbc files (needs fasm, i.e. an x86-64 host)
# make windows                 build/windows-x86_64 (fasm emits PE directly, no linker)
# make macos-obj               FASM objects for macOS x86-64 (then tools/build_macos.sh)
# Cross-building ARM64 on x86-64:
#   make test ARCH=arm64 CROSS=aarch64-linux-gnu- \
#        RUN="qemu-aarch64 -L /usr/aarch64-linux-gnu" PYTHON_TEST=0

HOST := $(shell uname -m)
ARCH ?= $(if $(filter aarch64,$(HOST)),arm64,x86_64)
FASM ?= fasm
CROSS ?=
CPP ?= cpp
RUN ?=
PYTHON_TEST ?= 1

BUILD := build
OUT   := $(BUILD)/$(ARCH)
BC    := $(BUILD)/bytecode
RT    := runtime/arch/$(ARCH)
T     := tests/layer1
SPEC  := $(wildcard spec/*.inc)
BYTECODE := $(addprefix $(BC)/,hello.axbc fib.axbc fiber.axbc jit.axbc jit_arm64.axbc jit_win64.axbc)
WIN   := $(BUILD)/windows-x86_64
WINBIN := $(addprefix $(WIN)/,libaxp.dll axp-runner.exe ffitest.dll native-fiber.exe)

ifeq ($(ARCH),arm64)
AS     := $(CROSS)as
LD     := $(CROSS)ld
READELF := $(CROSS)readelf
INTERP := /lib/ld-linux-aarch64.so.1
JIT    := jit_arm64.axbc
else
LD     := ld
READELF := readelf
INTERP := /lib64/ld-linux-x86-64.so.2
JIT    := jit.axbc
endif
EXE_LDFLAGS = -z noexecstack -dynamic-linker $(INTERP) -rpath '$$ORIGIN'

.PHONY: all bytecode windows macos-obj test clean

all: $(OUT)/libaxp.so $(OUT)/axp-runner $(OUT)/libffitest.so $(OUT)/native-fiber \
     $(BYTECODE)

bytecode: $(BYTECODE)

$(OUT) $(BC) $(OUT)/spec:
	mkdir -p $@

# --- Runtime and native programs ---------------------------------------------
ifeq ($(ARCH),arm64)

# spec/ uses FASM syntax; GNU as can read it once ';' comments and macro blocks are removed
GSPEC := $(patsubst spec/%,$(OUT)/spec/%,$(SPEC))
$(OUT)/spec/%.inc: spec/%.inc | $(OUT)/spec
	sed -e '/^macro /,/^}/d' -e 's/;.*$$//' $< > $@

ASFLAGS := -I $(OUT)/spec -I $(RT)

$(OUT)/core.pp.s: $(RT)/core.S $(wildcard $(RT)/*.inc) $(GSPEC) | $(OUT)
	$(CPP) -P -x assembler-with-cpp -o $@ $<

$(OUT)/core.o: $(OUT)/core.pp.s
	$(AS) $(ASFLAGS) -o $@ $<

$(OUT)/ffitest.o: $(T)/arm64/ffitest.S $(T)/arm64/compat.h | $(OUT)
	$(CPP) -P -x assembler-with-cpp -o $(OUT)/ffitest.pp.s $<
	$(AS) -o $@ $(OUT)/ffitest.pp.s

$(OUT)/%.o: $(T)/arm64/%.s $(GSPEC) | $(OUT)
	$(AS) $(ASFLAGS) -o $@ $<

else

$(OUT)/core.o: $(RT)/core.asm $(wildcard $(RT)/*.inc) $(SPEC) | $(OUT)
	$(FASM) $< $@

$(OUT)/%.o: $(T)/%.asm $(SPEC) | $(OUT)
	$(FASM) $< $@

endif

$(OUT)/libaxp.so: $(OUT)/core.o
	$(LD) -shared -Bsymbolic -z noexecstack -z text -soname libaxp.so -o $@ $<

$(OUT)/axp-runner: $(OUT)/runner.o $(OUT)/libaxp.so
	$(LD) $(EXE_LDFLAGS) -o $@ $< -L$(OUT) -laxp

$(OUT)/native-fiber: $(OUT)/test_native_fiber.o $(OUT)/libaxp.so
	$(LD) $(EXE_LDFLAGS) -o $@ $< -L$(OUT) -laxp

$(OUT)/libffitest.so: $(OUT)/ffitest.o
	$(LD) -shared -z noexecstack -o $@ $<

# --- Bytecode (shared by all architectures, except the JIT test with machine code)
$(BC)/%.axbc: $(T)/test_%.asm $(SPEC) | $(BC)
	$(FASM) $< $@

$(BC)/jit_arm64.axbc: $(T)/test_jit.asm $(SPEC) | $(BC)
	$(FASM) -d ARM64=1 $< $@

$(BC)/jit_win64.axbc: $(T)/test_jit.asm $(SPEC) | $(BC)
	$(FASM) -d WIN64=1 $< $@

# --- Windows x64 --------------------------------------------------------------
windows: $(WINBIN) $(BYTECODE)

$(WIN):
	mkdir -p $@

$(WIN)/libaxp.dll: runtime/arch/x86_64/core_win64.asm $(wildcard runtime/arch/x86_64/*.inc) $(SPEC) | $(WIN)
	$(FASM) $< $@

$(WIN)/axp-runner.exe: $(T)/win64/runner.asm | $(WIN)
	$(FASM) $< $@

$(WIN)/ffitest.dll: $(T)/win64/ffitest.asm | $(WIN)
	$(FASM) $< $@

$(WIN)/native-fiber.exe: $(T)/win64/native_fiber.asm | $(WIN)
	$(FASM) $< $@

# --- macOS x86-64: FASM emits ELF, converted to assembly here ------------------
MACOBJ := $(BUILD)/macos-x86_64/obj

$(MACOBJ):
	mkdir -p $@

# FASM writes ELF; tools/elf2macho.axp (an AXP program) turns it into Mach-O assembly
macos-obj: $(BYTECODE) $(OUT)/axp-runner $(OUT)/libaxp.so | $(MACOBJ)
	$(FASM) runtime/arch/x86_64/core_macos.asm $(MACOBJ)/core.o
	$(FASM) $(T)/macos/runner.asm $(MACOBJ)/runner.o
	$(FASM) $(T)/macos/native_fiber.asm $(MACOBJ)/native_fiber.o
	$(FASM) $(T)/ffitest.asm $(MACOBJ)/ffitest.o
	$(OUT)/axp-runner stdlib/seed/axpc.axbc --root stdlib build tools/elf2macho.axp -o $(MACOBJ)/elf2macho.axbc
	for n in core ffitest runner native_fiber; do $(OUT)/axp-runner $(MACOBJ)/elf2macho.axbc $(MACOBJ)/$$n.o $(MACOBJ)/$$n.s || exit 1; done

# --- Test ---------------------------------------------------------------------
# $(call expect,<file.axbc>,<expected stdout>)
define expect
	@out="$$($(RUN) $(OUT)/axp-runner $(BC)/$(1))"; rc=$$?; \
	  test $$rc -eq 0 && test "$$out" = "$(2)" \
	  && echo "PASS $(1)" || { echo "FAIL $(1) (rc=$$rc, out=$$out)"; exit 1; }
endef

# $(call reject,<name>,<file>): the runner must return 70
define reject
	@$(RUN) $(OUT)/axp-runner $(2) 2>/dev/null; rc=$$?; \
	  test $$rc -eq 70 && echo "PASS $(1)" || { echo "FAIL $(1) (rc=$$rc)"; exit 1; }
endef

test: all
	$(call expect,hello.axbc,Hello from AXP!)
	$(call expect,fib.axbc,fib(30) = 832040 OK)
	$(call expect,fiber.axbc,)
	$(call expect,$(JIT),JIT code cache OK)
	@$(RUN) $(OUT)/native-fiber && echo "PASS native fiber"
	@printf 'XXXX' | cat - $(BC)/hello.axbc > $(OUT)/bad_magic.axbc
	$(call reject,bad magic,$(OUT)/bad_magic.axbc)
	@head -c 40 $(BC)/hello.axbc > $(OUT)/truncated.axbc
	$(call reject,truncated,$(OUT)/truncated.axbc)
	@! $(READELF) -d $(OUT)/libaxp.so | grep -q NEEDED && echo "PASS no libc"
ifeq ($(PYTHON_TEST),1)
	@python3 -I -u -X faulthandler $(T)/test_vm.py $(OUT) $(BC)
	@sh stdlib/tests/run.sh $(OUT)/axp-runner
endif

clean:
	rm -rf $(BUILD)

# Rebuild the committed compiler image after changing stdlib/ (compiles twice so
# that the seed is what the new compiler produces itself)
.PHONY: seed
seed: $(OUT)/axp-runner $(OUT)/libaxp.so
	$(RUN) $(OUT)/axp-runner stdlib/seed/axpc.axbc --root stdlib build stdlib/compiler/*.axp -o $(OUT)/axpc.axbc
	$(RUN) $(OUT)/axp-runner $(OUT)/axpc.axbc --root stdlib build stdlib/compiler/*.axp -o stdlib/seed/axpc.axbc
