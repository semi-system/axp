; =============================================================================
; ffitest.dll: same functions as tests/layer1/ffitest.asm, Microsoft x64 convention
; =============================================================================
format PE64 console DLL

include '../../../runtime/arch/x86_64/pe.inc'

section '.text' code readable executable

; i64 sum8(a..h): a-d in registers, the rest after 32 bytes of shadow space
ffi_sum8:
    imul    rdx, 2
    imul    r8, 3
    imul    r9, 4
    lea     rax, [rcx + rdx]
    add     rax, r8
    add     rax, r9
repeat 4
    imul    rdx, [rsp + 32 + % * 8], % + 4
    add     rax, rdx
end repeat
    ret

ffi_sum10:
    imul    rdx, 2
    imul    r8, 3
    imul    r9, 4
    lea     rax, [rcx + rdx]
    add     rax, r8
    add     rax, r9
repeat 6
    imul    rdx, [rsp + 32 + % * 8], % + 4
    add     rax, rdx
end repeat
    ret

; double mix(i64 a, double x, i64 b, double y) = a*x + b*y  (positional)
ffi_mix:
    cvtsi2sd xmm0, rcx
    cvtsi2sd xmm2, r8
    mulsd   xmm0, xmm1
    mulsd   xmm2, xmm3
    addsd   xmm0, xmm2
    ret

ffi_neg32:
    mov     eax, -5
    ret

; 1 if RSP at entry is correct
ffi_aligned:
    lea     rax, [rsp + 8]
    and     eax, 15
    cmp     eax, 1
    sbb     eax, eax
    and     eax, 1
    ret

section '.edata' export data readable

    PE_EXPORTS 'ffitest.dll', \
        'ffi_aligned', ffi_aligned, \
        'ffi_mix', ffi_mix, \
        'ffi_neg32', ffi_neg32, \
        'ffi_sum10', ffi_sum10, \
        'ffi_sum8', ffi_sum8

section '.reloc' fixups data readable discardable
    dd 0, 8                                 ; a valid empty fixup table
