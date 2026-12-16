# AXP

AXP is a systems language built for maximum hardware performance:

- **No GC, no hidden runtime, no libc.** Memory is managed manually with `defer` and virtual-memory arenas. The allocator context lives in dedicated registers.
- **Natural-language-like syntax** with `$` variables, braces and mandatory `;`.
- **A self-written backend:** custom SSA IR → machine code → static ELF64. No LLVM, no C, no external linker.
- **A Python bootstrap compiler (`axpc0`)** that leads to a self-hosted compiler, verified by the fixpoint `axpc2 == axpc3`.
- **x86_64 first;** arm64 is a separate track after x86_64 self-hosting.

```axp
module app;

struct User {
    $name: string;
    $age: int;
    function greet() { println("Hello, ", $self.name); }
}

function main(): int {
    let $user = User("Alex", 25);
    var $count = 0;
    for $i in 0 until 10 { $count += $i; }
    $user.greet();
    println("Count: ", $count);
    return 0;
}
```

## Status
AXP is at milestone **M0**: the spec is being frozen and the repository set up. Nothing compiles yet. See [PROGRESS.md](PROGRESS.md).

## Documents
- [PLAN.md](PLAN.md): the frozen design and milestones.
- [RULE.md](RULE.md): binding working rules (English-only repo, commit rules, tests, benchmarks).
- [PROGRESS.md](PROGRESS.md): status, next steps, decision log.

## Running checks
Tests and benchmarks run on GitHub Actions. To run them locally on Linux or WSL:

```sh
python3 tools/run_tests.py
sh tools/bench_docker.sh        # benchmarks in the pinned Docker image
python3 tools/bench.py           # benchmark plan without Docker (not comparable)
python3 tools/check_commits.py
```

## Security notes
v1 does not emit CET (`endbr64`, shadow-stack notes) or retpolines. See PLAN §11.5.
