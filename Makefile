# make [test]                  build/test for the host architecture
# make bytecode                .axbc files (needs fasm, i.e. an x86-64 host)
# make windows                 build/windows-x86_64 (fasm emits PE directly, no linker)
# make macos-obj               FASM objects for macOS x86-64 (then tools/build_macos.sh)
# Cross-building ARM64 on x86-64:
#   make test ARCH=arm64 CROSS=aarch64-linux-gnu- \
#        RUN="qemu-aarch64 -L /usr/aarch64-linux-gnu" FULL_TEST=0

HOST := $(shell uname -m)
ARCH ?= $(if $(filter aarch64,$(HOST)),arm64,x86_64)
FASM ?= fasm
CROSS ?=
CPP ?= cpp
RUN ?=
FULL_TEST ?= 1

BUILD := build
OUT   := $(BUILD)/$(ARCH)
BC    := $(BUILD)/bytecode
RT    := runtime/arch/$(ARCH)
T     := tests/layer1
SPEC  := $(wildcard spec/*.inc)
BYTECODE := $(addprefix $(BC)/,hello.axbc fib.axbc fiber.axbc jit.axbc jit_arm64.axbc jit_win64.axbc)
WIN   := $(BUILD)/windows-x86_64
WINBIN := $(addprefix $(WIN)/,libaxp.dll axp-runner.exe ffitest.dll native-fiber.exe testhost.exe)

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

.PHONY: all bytecode windows macos-obj single-runner test clean

all: $(OUT)/testhost $(OUT)/libaxp.so $(OUT)/axp-runner $(OUT)/axp-single-runner \
     $(OUT)/libffitest.so $(OUT)/native-fiber $(BYTECODE)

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

$(OUT)/testhost.o: $(T)/arm64/runner.s $(GSPEC) | $(OUT)
	$(AS) $(ASFLAGS) --defsym TESTHOST=1 -o $@ $<

$(OUT)/%.o: $(T)/arm64/%.s $(GSPEC) | $(OUT)
	$(AS) $(ASFLAGS) -o $@ $<

$(OUT)/single_runner.o: $(T)/arm64/single_runner.s | $(OUT)
	$(AS) -o $@ $<

else

$(OUT)/core.o: $(RT)/core.asm $(wildcard $(RT)/*.inc) $(SPEC) | $(OUT)
	$(FASM) $< $@

$(OUT)/testhost.o: $(T)/runner.asm $(SPEC) | $(OUT)
	$(FASM) -d TESTHOST=1 $< $@

$(OUT)/%.o: $(T)/%.asm $(SPEC) | $(OUT)
	$(FASM) $< $@

$(OUT)/single_runner.o: $(T)/single_runner.asm | $(OUT)
	$(FASM) $< $@

endif

$(OUT)/libaxp.so: $(OUT)/core.o
	$(LD) -shared -Bsymbolic -z noexecstack -z text -soname libaxp.so -o $@ $<

$(OUT)/testhost: $(OUT)/testhost.o $(OUT)/libaxp.so $(OUT)/libffitest.so
	$(LD) $(EXE_LDFLAGS) -o $@ $< -L$(OUT) -laxp -lffitest

$(OUT)/axp-runner: $(OUT)/runner.o $(OUT)/libaxp.so
	$(LD) $(EXE_LDFLAGS) -o $@ $< -L$(OUT) -laxp

$(OUT)/axp-single-runner: $(OUT)/single_runner.o $(OUT)/core.o
	$(LD) -z noexecstack -o $@ $^

single-runner: $(OUT)/axp-single-runner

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

$(WIN)/testhost.exe: $(T)/win64/runner.asm | $(WIN)
	$(FASM) -d TESTHOST=1 $< $@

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
	$(FASM) -d TESTHOST=1 $(T)/macos/runner.asm $(MACOBJ)/testhost.o
	$(OUT)/axp-runner stdlib/seed/axpc.axbc --root stdlib build tools/elf2macho.axp -o $(MACOBJ)/elf2macho.axbc
	for n in core ffitest runner native_fiber testhost; do $(OUT)/axp-runner $(MACOBJ)/elf2macho.axbc $(MACOBJ)/$$n.o $(MACOBJ)/$$n.s || exit 1; done

# --- Test ---------------------------------------------------------------------
test: all
ifeq ($(FULL_TEST),1)
	@sh $(T)/run.sh $(OUT) $(BC) $(JIT)
	@sh stdlib/tests/run.sh $(OUT)/axp-runner
else
	@for n in hello fib fiber $(basename $(JIT)); do $(RUN) $(OUT)/axp-runner $(BC)/$$n.axbc || exit 1; done
	@$(RUN) $(OUT)/native-fiber && echo "PASS native fiber"
endif

clean:
	rm -rf $(BUILD)

# Rebuild the committed compiler image after changing stdlib/ (compiles twice so
# that the seed is what the new compiler produces itself)
.PHONY: seed
seed: $(OUT)/axp-runner $(OUT)/libaxp.so
	sh tools/embed-stdlib.sh $(OUT)/embedded_stdlib.axp
	$(RUN) $(OUT)/axp-runner stdlib/seed/axpc.axbc --root stdlib build stdlib/compiler/*.axp $(OUT)/embedded_stdlib.axp -o $(OUT)/axpc.axbc
	$(RUN) $(OUT)/axp-runner $(OUT)/axpc.axbc --root stdlib build stdlib/compiler/*.axp $(OUT)/embedded_stdlib.axp -o stdlib/seed/axpc.axbc
	rm -f $(OUT)/embedded_stdlib.axp
