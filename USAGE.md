# AXP release: use cases and quick start

Release archives are platform-specific and do not include example programs. Bring your own `.axp` source file.

## What is in the archive?

- `axp` or `axp.cmd`: command wrapper
- `axpc.axbc`: the AXP compiler, already compiled to AXP bytecode
- `bin/`: platform runtime and shared runtime library
- `bin/axp-single-runner`: Linux-only runner used to build self-contained executables

Compiler definitions and standard library sources are embedded in `axpc.axbc`; no `spec/` or editable `stdlib/lib/` directory is required in the archive. The compiler compiles `.axp` source files; the runtime executes generated `.axbc` bytecode. No C compiler is required.

An application bytecode image contains only the reachable standard library functions it uses. The standalone Linux executable embeds that image and the assembly runtime.

Embedding removes the separate library source files, but it is not a tamper-proof security boundary. Verify the release checksum and run only trusted AXP programs; AXP bytecode is not sandboxed.

## 1. Run an AXP program

Put your source file, for example `app.axp`, in or next to the extracted release directory.

Linux and macOS:

```sh
./axp run app.axp
./axp run app.axp arg1 arg2
```

Windows PowerShell:

```powershell
.\axp.cmd run .\app.axp
.\axp.cmd run .\app.axp arg1 arg2
```

## 2. Build and run bytecode

Build a reusable `.axbc` file:

```sh
./axp build app.axp -o app.axbc
./bin/axp-runner app.axbc
```

On Windows:

```powershell
.\axp.cmd build .\app.axp -o .\app.axbc
.\bin\axp-runner.exe .\app.axbc
```

You can pass multiple source files to `build`; the output is one bytecode image.

## 3. Build one Linux executable

Linux releases include an assembly runner that lets `axp` produce a self-contained executable:

```sh
./axp build --single app.axp -o app
./app
```

The target defaults to the current architecture. To select it explicitly:

```sh
./axp build --single --os linux --arch x86_64 app.axp -o app
./axp build --single --os linux --arch arm64 app.axp -o app
```

Use the architecture matching the Linux release bundle. The resulting executable embeds the runtime and compiled program; it can run without the AXP release directory.

## 4. Deploy a server

For a server program such as `server.axp`, run it directly:

```sh
./axp run server.axp
```

Or, on Linux, build a standalone executable for deployment:

```sh
./axp build --single server.axp -o server
./server
```

The release archive intentionally omits sample server sources. For production deployment, configure TLS and request limits in a reverse proxy such as Nginx.

## Platform notes

- Linux: supports `run`, bytecode builds, and single-file executable builds.
- macOS: supports `run` and bytecode builds.
- Windows: use `axp.cmd`; supports `run` and bytecode builds.

Check that you downloaded the archive matching the operating system and CPU architecture of the machine where you intend to run it.
