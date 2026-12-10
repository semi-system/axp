// =============================================================================
// HAL ARM64: phân bổ thanh ghi VM
// x19-x28 là callee-saved (AAPCS64), sống sót qua syscall và FFI
// =============================================================================

#if defined(__APPLE__) || defined(_WIN32)
#define AXP_PAL 1
#endif

VJT     .req x19            // Jump Table
VIP     .req x20            // con trỏ lệnh bytecode
VREGS   .req x21            // cửa sổ thanh ghi hiện tại
VARENA  .req x22            // arena gốc của VM
VCTX    .req x23            // VM context
VFP     .req x24            // ô call frame trống kế tiếp

// Nhảy tới handler của lệnh tại VIP
.macro DISPATCH
    ldrb    w9, [VIP]
    ldr     x10, [VJT, x9, lsl #3]
    br      x10
.endm

// Sang lệnh kế tiếp (pre-index: cộng và nạp trong một lệnh)
.macro NEXT
    ldrb    w9, [VIP, #AXP_INS_SIZE]!
    ldr     x10, [VJT, x9, lsl #3]
    br      x10
.endm

// x<n> = địa chỉ zval của toán hạng tại [VIP + pos]
.macro RADDR n, pos
    ldrb    w\n, [VIP, #\pos]
    add     x\n, VREGS, x\n, lsl #ZVAL_SHIFT
.endm

// Ghi type (aux = 0) của zval tại addr
.macro SETTYPE addr, type
    mov     x9, #\type
    str     x9, [\addr, #ZVAL_TYPE]
.endm

// reg = địa chỉ của symbol (PIC)
.macro ADDR reg, sym
#ifdef __APPLE__
    adrp    \reg, \sym\()@PAGE
    add     \reg, \reg, \sym\()@PAGEOFF
#else
    adrp    \reg, \sym
    add     \reg, \reg, :lo12:\sym
#endif
.endm

// Khai báo hàm xuất ra ngoài.
//   Linux:          \name
//   Windows, macOS: \name nội bộ + core_\name cho runtime/pal/exports.c bọc lại
.macro FUNC name
#if defined(__APPLE__)
    .global _core_\name
_core_\name:
#elif defined(_WIN32)
    .global core_\name
core_\name:
#else
    .global \name
    .type   \name, %function
#endif
\name:
.endm

// Tên symbol C
#ifdef __APPLE__
#define CSYM(name) _##name
#else
#define CSYM(name) name
#endif
