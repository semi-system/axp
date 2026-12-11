; =============================================================================
; Hybrid adaptive I/O on io_uring
;   Under load: poll the CQ in userspace (with SQPOLL, submitting needs no syscall either)
;   Idle: once the spins run out, sleep in io_uring_enter (0% CPU)
; x86-64 is TSO, so plain loads/stores already give acquire/release.
; =============================================================================

IORING_SETUP_SQPOLL     = 2
IORING_ENTER_GETEVENTS  = 1
IORING_ENTER_SQ_WAKEUP  = 2
IORING_SQ_NEED_WAKEUP   = 1
IORING_OFF_SQ_RING      = 0
IORING_OFF_CQ_RING      = 0x8000000
IORING_OFF_SQES         = 0x10000000
MAP_SHARED_POPULATE     = 0x8001
LINUX_EINTR             = 4
LINUX_EBADF             = 9
LINUX_EBUSY             = 16
URING_PARAMS_SIZE       = 120
SQE_SIZE                = 64

; rax = mmap(len = rsi) of the ring fd at offset r9. R12 = ring
uring_map:
    mov     rdx, rsi                        ; a2 = len
    push    r9                              ; a6 = offset
    mov     r9, [r12 + URING_FD]            ; a5 = fd
    mov     rdi, AXP_SYS_MMAP
    xor     esi, esi
    mov     rcx, PROT_RW
    mov     r8, MAP_SHARED_POPULATE
    call    axp_sys
    add     rsp, 8
    ret

; int64 axp_uring_init(ring*, u32 entries, u32 flags)   -> 0 / -errno
axp_uring_init:
    push    rbx
    push    r12
    push    r13
    mov     r12, rdi                        ; ring
    mov     r13d, esi                       ; entries
    mov     eax, edx                        ; flags
    sub     rsp, URING_PARAMS_SIZE + 8
    xor     ecx, ecx
.zero_params:
    mov     qword [rsp + rcx], 0
    add     ecx, 8
    cmp     ecx, URING_PARAMS_SIZE
    jb      .zero_params
    xor     ecx, ecx
.zero_ring:
    mov     qword [r12 + rcx], 0
    add     ecx, 8
    cmp     ecx, AXP_URING_SIZE
    jb      .zero_ring
    mov     qword [r12 + URING_FD], -1      ; a failed ring owns no descriptor
    mov     [rsp + 8], eax                  ; params.flags
    mov     [r12 + URING_FLAGS], rax
    mov     dword [rsp + 16], 100           ; sq_thread_idle (ms)

    mov     rdi, AXP_SYS_URING_SETUP
    mov     esi, r13d
    mov     rdx, rsp
    call    axp_sys
    test    rax, rax
    js      .out
    mov     [r12 + URING_FD], rax

    ; SQ ring: sq_off.array + sq_entries * 4
    mov     esi, [rsp + 64]
    mov     eax, [rsp + 0]
    lea     rsi, [rsi + rax*4]
    mov     [r12 + URING_SQ_LEN], rsi
    mov     r9d, IORING_OFF_SQ_RING
    call    uring_map
    cmp     rax, -4095
    jae     .fail
    mov     [r12 + URING_SQ_MAP], rax

    mov     edx, [rsp + 40]
    add     rdx, rax
    mov     [r12 + URING_SQ_HEAD], rdx
    mov     edx, [rsp + 44]
    add     rdx, rax
    mov     [r12 + URING_SQ_TAIL], rdx
    mov     edx, [rsp + 48]
    mov     edx, [rax + rdx]
    mov     [r12 + URING_SQ_MASK], rdx
    mov     edx, [rsp + 56]
    add     rdx, rax
    mov     [r12 + URING_SQ_FLAGS], rdx
    mov     edx, [rsp + 64]
    add     rdx, rax
    mov     [r12 + URING_SQ_ARRAY], rdx
    mov     edx, [rsp + 0]
    mov     [r12 + URING_SQ_ENTRIES], rdx

    ; CQ ring: cq_off.cqes + cq_entries * 16
    mov     esi, [rsp + 100]
    mov     eax, [rsp + 4]
    shl     rax, 4
    add     rsi, rax
    mov     [r12 + URING_CQ_LEN], rsi
    mov     r9d, IORING_OFF_CQ_RING
    call    uring_map
    cmp     rax, -4095
    jae     .fail
    mov     [r12 + URING_CQ_MAP], rax
    mov     edx, [rsp + 80]
    add     rdx, rax
    mov     [r12 + URING_CQ_HEAD], rdx
    mov     edx, [rsp + 84]
    add     rdx, rax
    mov     [r12 + URING_CQ_TAIL], rdx
    mov     edx, [rsp + 88]
    mov     edx, [rax + rdx]
    mov     [r12 + URING_CQ_MASK], rdx
    mov     edx, [rsp + 100]
    add     rdx, rax
    mov     [r12 + URING_CQES], rdx

    mov     esi, [rsp + 0]
    shl     rsi, 6                          ; * SQE_SIZE
    mov     [r12 + URING_SQES_LEN], rsi
    mov     r9d, IORING_OFF_SQES
    call    uring_map
    cmp     rax, -4095
    jae     .fail
    mov     [r12 + URING_SQES], rax
    xor     eax, eax
    jmp     .out
.fail:
    mov     rbx, rax
    mov     rdi, r12
    call    axp_uring_close
    mov     rax, rbx
.out:
    add     rsp, URING_PARAMS_SIZE + 8
    pop     r13
    pop     r12
    pop     rbx
    ret

; int64 axp_uring_submit(ring*, const sqe* /* 64 byte */)   -> 1 / -errno
axp_uring_submit:
    mov     r8, rdi                         ; ring
    cmp     qword [r8 + URING_SQES], 0      ; failed or closed ring
    je      .bad_ring
    mov     rax, [r8 + URING_SQ_TAIL]
    mov     ecx, [rax]                      ; tail
    mov     rax, [r8 + URING_SQ_HEAD]
    mov     edx, ecx
    sub     edx, [rax]
    cmp     edx, [r8 + URING_SQ_ENTRIES]
    jae     .full
    mov     edx, ecx
    and     edx, [r8 + URING_SQ_MASK]       ; slot index
    mov     rax, [r8 + URING_SQ_ARRAY]
    mov     [rax + rdx*4], edx
    mov     edi, edx
    shl     rdi, 6
    add     rdi, [r8 + URING_SQES]
    mov     ecx, SQE_SIZE / 8
    rep     movsq                           ; rsi = source sqe
    mov     rax, [r8 + URING_SQ_TAIL]
    mov     ecx, [rax]
    inc     ecx
    mov     [rax], ecx                      ; publish

    test    qword [r8 + URING_FLAGS], IORING_SETUP_SQPOLL
    jz      .enter
    mfence
    mov     rax, [r8 + URING_SQ_FLAGS]
    test    dword [rax], IORING_SQ_NEED_WAKEUP
    jz      .polled
    mov     rsi, [r8 + URING_FD]
    mov     rdi, AXP_SYS_URING_ENTER
    mov     edx, 1
    xor     ecx, ecx
    mov     r8d, IORING_ENTER_SQ_WAKEUP
    xor     r9d, r9d
    push    0
    call    axp_sys
    add     rsp, 8
    test    rax, rax
    js      .done
.polled:
    mov     eax, 1
.done:
    ret
.enter:
    mov     rsi, [r8 + URING_FD]
    mov     rdi, AXP_SYS_URING_ENTER
    mov     edx, 1                          ; to_submit
    xor     ecx, ecx                        ; min_complete
    xor     r8d, r8d                        ; flags
    xor     r9d, r9d
    push    0
    call    axp_sys
    add     rsp, 8
    ret
.full:
    mov     rax, -LINUX_EBUSY
    ret
.bad_ring:
    mov     rax, -LINUX_EBADF
    ret

; int64 axp_uring_wait(ring*, cqe* out /* 16 byte */, u64 spins)  -> 0 / -errno
axp_uring_wait:
    mov     r8, rdi
    cmp     qword [r8 + URING_SQES], 0
    je      .bad_ring
.check:
    mov     rax, [r8 + URING_CQ_HEAD]
    mov     ecx, [rax]                      ; head
    mov     r9, [r8 + URING_CQ_TAIL]
    cmp     ecx, [r9]
    jne     .ready
    test    rdx, rdx
    jz      .sleep
    dec     rdx
    pause
    jmp     .check
.sleep:
    push    rsi
    push    rdx
    push    r8
    mov     rsi, [r8 + URING_FD]
    mov     rdi, AXP_SYS_URING_ENTER
    xor     edx, edx                        ; to_submit
    mov     ecx, 1                          ; min_complete
    mov     r8d, IORING_ENTER_GETEVENTS
    xor     r9d, r9d
    push    0
    call    axp_sys
    add     rsp, 8
    pop     r8
    pop     rdx
    pop     rsi
    test    rax, rax
    jns     .check
    cmp     rax, -LINUX_EINTR
    je      .check
    ret
.ready:
    mov     edx, ecx
    and     edx, [r8 + URING_CQ_MASK]
    shl     rdx, 4                          ; * 16 byte / CQE
    add     rdx, [r8 + URING_CQES]
    movups  xmm0, [rdx]
    movups  [rsi], xmm0
    inc     ecx
    mov     [rax], ecx                      ; give the slot back to the kernel
    xor     eax, eax
    ret
.bad_ring:
    mov     rax, -LINUX_EBADF
    ret

; Unmap [r12 + ptr_off] if it was mapped
macro URING_UNMAP ptr_off, len_off
{
local skip
    mov     rsi, [r12 + ptr_off]
    test    rsi, rsi
    jz      skip
    mov     rdx, [r12 + len_off]
    mov     rdi, AXP_SYS_MUNMAP
    call    axp_sys
    mov     qword [r12 + ptr_off], 0
skip:
}

; void axp_uring_close(ring*)   only for a ring that axp_uring_init has seen
axp_uring_close:
    push    r12
    mov     r12, rdi
    URING_UNMAP URING_SQES, URING_SQES_LEN
    URING_UNMAP URING_CQ_MAP, URING_CQ_LEN
    URING_UNMAP URING_SQ_MAP, URING_SQ_LEN
    mov     rsi, [r12 + URING_FD]
    mov     rdi, AXP_SYS_CLOSE
    call    axp_sys
    mov     qword [r12 + URING_FD], -1
    pop     r12
    ret
