"""Encoder golden cases (M4, PLAN §9: "so sanh voi objdump/llvm-mc").

Each entry's bytes were verified once, by hand, against a real
`objdump -D -b binary -m i386:x86-64 -M intel` disassembly during
development (PROGRESS.md's M4 decision log records this and the two
real encoding bugs that comparison caught). The committed golden file
(`instructions.expected`) is *that already-verified* output, so the
`encode` stage itself -- run on every push, including on Windows --
stays a plain byte-identity check with no `objdump`/Linux dependency,
matching this stage's `needs_linux = False` in `tools/run_tests.py`.
"""

from bootstrap.axpc0.target.x86_64 import encode as E
from bootstrap.axpc0.target.x86_64 import regs as R


def _b(data):
    return data[0] if isinstance(data, tuple) else data


def cases():
    return [
        ("mov rax,imm64(5)", _b(E.mov_imm64(R.RAX, 5))),
        ("mov r15,imm64(5)", _b(E.mov_imm64(R.R15, 5))),
        ("mov eax,ecx", _b(E.mov_rr(4, R.RAX, R.RCX))),
        ("mov rax,rcx", _b(E.mov_rr(8, R.RAX, R.RCX))),
        ("mov al,cl", _b(E.mov_rr(1, R.RAX, R.RCX))),
        ("mov dil,sil", _b(E.mov_rr(1, R.RDI, R.RSI))),
        ("mov rax,[rbp-8]", _b(E.mov_load(8, R.RAX, E.Mem(R.RBP, -8)))),
        ("mov eax,[rbp-8]", _b(E.mov_load(4, R.RAX, E.Mem(R.RBP, -8)))),
        ("movzx rax,byte[rbp-1]", _b(E.mov_load(1, R.RAX, E.Mem(R.RBP, -1), signed=False))),
        ("movsx rax,byte[rbp-1]", _b(E.mov_load(1, R.RAX, E.Mem(R.RBP, -1), signed=True))),
        ("movsxd rax,dword[rbp-4]", _b(E.mov_load(4, R.RAX, E.Mem(R.RBP, -4), signed=True))),
        ("mov [rbp-8],rax", _b(E.mov_store(8, E.Mem(R.RBP, -8), R.RAX))),
        ("mov [r12-8],rax", _b(E.mov_store(8, E.Mem(R.R12, -8), R.RAX))),
        ("mov [rbp],rax", _b(E.mov_store(8, E.Mem(R.RBP, 0), R.RAX))),
        ("lea rax,[rbp-16]", _b(E.lea(8, R.RAX, E.Mem(R.RBP, -16)))),
        ("lea rax,[rip+0]", _b(E.lea(8, R.RAX, E.RipMem(0)))),
        ("add rax,rcx", _b(E.alu_rr("add", 8, R.RAX, R.RCX))),
        ("add eax,ecx", _b(E.alu_rr("add", 4, R.RAX, R.RCX))),
        ("add al,cl", _b(E.alu_rr("add", 1, R.RAX, R.RCX))),
        ("sub rax,rcx", _b(E.alu_rr("sub", 8, R.RAX, R.RCX))),
        ("and rax,rcx", _b(E.alu_rr("and", 8, R.RAX, R.RCX))),
        ("or rax,rcx", _b(E.alu_rr("or", 8, R.RAX, R.RCX))),
        ("xor rax,rcx", _b(E.alu_rr("xor", 8, R.RAX, R.RCX))),
        ("cmp rax,rcx", _b(E.alu_rr("cmp", 8, R.RAX, R.RCX))),
        ("imul rax,rcx", _b(E.alu_rr("imul", 8, R.RAX, R.RCX))),
        ("neg rax", _b(E.neg_or_not("neg", 8, R.RAX))),
        ("not rax", _b(E.neg_or_not("not", 8, R.RAX))),
        ("idiv rcx", _b(E.div_or_idiv("idiv", 8, R.RCX))),
        ("div rcx", _b(E.div_or_idiv("div", 8, R.RCX))),
        ("cqo", _b(E.cqo_cdq(8))),
        ("cdq", _b(E.cqo_cdq(4))),
        ("shl rax,cl", _b(E.shift("shl", 8, R.RAX))),
        ("sar eax,cl", _b(E.shift("sar", 4, R.RAX))),
        ("sete al", _b(E.setcc("e", R.RAX))),
        ("setl cl", _b(E.setcc("l", R.RCX))),
        ("jmp rel32(0)", _b(E.jmp_rel32(0))),
        ("je rel32(0)", _b(E.jcc_rel32("e", 0))),
        ("call rel32(0)", _b(E.call_rel32(0))),
        ("call rax", _b(E.call_r64(R.RAX))),
        ("call r11", _b(E.call_r64(R.R11))),
        ("ret", _b(E.ret())),
        ("push r12", _b(E.push(R.R12))),
        ("pop r12", _b(E.pop(R.R12))),
        ("syscall", _b(E.syscall())),
        ("movsd xmm0,[rbp-8]", _b(E.movsd_load(0, E.Mem(R.RBP, -8)))),
        ("addsd xmm0,xmm1", _b(E.addsd_rr(0, 1))),
        ("vaddsd xmm0,xmm1,xmm2", _b(E.vaddsd_rr(0, 1, 2))),
        ("movss xmm0,[rbp-4]", _b(E.movs_load(4, 0, E.Mem(R.RBP, -4)))),
        ("movsd [rbp-8],xmm1", _b(E.movs_store(8, E.Mem(R.RBP, -8), 1))),
        ("subsd xmm0,xmm1", E.s_binop_rr("sub", 8, 0, 1)),
        ("mulss xmm2,xmm3", E.s_binop_rr("mul", 4, 2, 3)),
        ("divsd xmm0,xmm1", E.s_binop_rr("div", 8, 0, 1)),
        ("ucomisd xmm0,xmm1", E.ucomis_rr(8, 0, 1)),
        ("ucomiss xmm0,xmm1", E.ucomis_rr(4, 0, 1)),
        ("xorpd xmm0,xmm1", E.xorp_rr(8, 0, 1)),
        ("xorps xmm0,xmm1", E.xorp_rr(4, 0, 1)),
        ("cvtsi2sd xmm0,rax", E.cvtsi2s_rr(8, 0, R.RAX)),
        ("cvtsi2ss xmm0,rax", E.cvtsi2s_rr(4, 0, R.RAX)),
        ("cvttsd2si rax,xmm0", E.cvttsi2s_rr(8, R.RAX, 0)),
        ("cvttss2si rax,xmm0", E.cvttsi2s_rr(4, R.RAX, 0)),
        ("cvtss2sd xmm0,xmm1", E.cvts2s_rr(4, 0, 1)),
        ("cvtsd2ss xmm0,xmm1", E.cvts2s_rr(8, 0, 1)),
        ("sqrtsd xmm0,xmm1", E.sqrts_rr(8, 0, 1)),
        ("sqrtss xmm0,xmm1", E.sqrts_rr(4, 0, 1)),
        ("andpd xmm0,xmm1", E.andp_rr(8, 0, 1)),
        ("andps xmm0,xmm1", E.andp_rr(4, 0, 1)),
        ("roundsd xmm0,xmm1,floor", E.rounds_rr("floor", 8, 0, 1)),
        ("roundsd xmm0,xmm1,ceil", E.rounds_rr("ceil", 8, 0, 1)),
        ("roundss xmm0,xmm1,floor", E.rounds_rr("floor", 4, 0, 1)),
        ("minsd xmm0,xmm1", E.s_binop_rr("min", 8, 0, 1)),
        ("maxsd xmm0,xmm1", E.s_binop_rr("max", 8, 0, 1)),
        ("sub rsp,32", _b(E.alu_imm32("sub", 8, R.RSP, 32))),
        ("add rsp,32", _b(E.alu_imm32("add", 8, R.RSP, 32))),
        ("sub rsp,0x1234", _b(E.alu_imm32("sub", 8, R.RSP, 0x1234))),
        ("leave", _b(E.leave())),
        ("int3", _b(E.int3())),
        ("clc", _b(E.clc())),
        ("stc", _b(E.stc())),
        ("mfence", _b(E.mfence())),
        ("xchg [rax],rcx", _b(E.xchg(8, E.Mem(R.RAX, 0), R.RCX))),
        ("lock xadd [rax],rcx", _b(E.lock_xadd(8, E.Mem(R.RAX, 0), R.RCX))),
        ("lock cmpxchg [rdx],rcx", _b(E.lock_cmpxchg(8, E.Mem(R.RDX, 0), R.RCX))),
        ("lock xadd [rax],ecx", _b(E.lock_xadd(4, E.Mem(R.RAX, 0), R.RCX))),
        ("ldmxcsr [rip+0]", _b(E.ldmxcsr(E.RipMem(0)))),
        ("ldmxcsr [rbp-4]", _b(E.ldmxcsr(E.Mem(R.RBP, -4)))),
        ("stmxcsr [rbp-8]", _b(E.stmxcsr(E.Mem(R.RBP, -8)))),
        ("stmxcsr [rip+0]", _b(E.stmxcsr(E.RipMem(0)))),
    ]
