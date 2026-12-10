// =============================================================================
// Logical Syscall trên OS không phải Linux: chuyển cho lớp C (runtime/pal/).
// Cùng quy ước AAPCS64 (7 tham số nằm trong x0-x6) nên chỉ cần nhảy sang.
// =============================================================================
FUNC axp_sys
    b       CSYM(axp_pal_sys)
