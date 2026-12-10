// =============================================================================
// ARM64 HAL: VM register allocation
// x19-x28 are callee-saved (AAPCS64) and survive syscalls and FFI
// =============================================================================

VJT     .req x19            // Jump Table
VIP     .req x20            // bytecode instruction pointer
VREGS   .req x21            // current register window
VARENA  .req x22            // root arena of the VM
VCTX    .req x23            // VM context
VFP     .req x24            // next free call-frame slot

// Jump to the handler of the instruction at VIP
.macro DISPATCH
    ldrb    w9, [VIP]
    ldr     x10, [VJT, x9, lsl #3]
    br      x10
.endm

// Advance to the next instruction (pre-index: add and load in one)
.macro NEXT
    ldrb    w9, [VIP, #AXP_INS_SIZE]!
    ldr     x10, [VJT, x9, lsl #3]
    br      x10
.endm

// x<n> = address of the operand zval at [VIP + pos]
.macro RADDR n, pos
    ldrb    w\n, [VIP, #\pos]
    add     x\n, VREGS, x\n, lsl #ZVAL_SHIFT
.endm

// Store the type (aux = 0) of the zval at addr
.macro SETTYPE addr, type
    mov     x9, #\type
    str     x9, [\addr, #ZVAL_TYPE]
.endm

// reg = address of a symbol (PIC)
.macro ADDR reg, sym
#ifdef __APPLE__
    adrp    \reg, \sym\()@PAGE
    add     \reg, \reg, \sym\()@PAGEOFF
#else
    adrp    \reg, \sym
    add     \reg, \reg, :lo12:\sym
#endif
.endm

// Declare an exported function (Mach-O prefixes "_")
.macro FUNC name
#if defined(__APPLE__)
    .global _\name
_\name:
#elif defined(_WIN32)
    .global \name
#else
    .global \name
    .type   \name, %function
#endif
\name:
.endm
