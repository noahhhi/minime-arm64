#!/usr/bin/env python3
"""Relay MinIME Unix sockets through the private vsock namespace of one muvm."""

import argparse
import asyncio
import contextlib
import os
from pathlib import Path
import signal
import socket
import tempfile

# muvm forwards guest connections on 50000..50199 to krun/socket/port-N.
ENGINE_PORT = 50199
NETD_PORT = 50198
NETD = "minime-netd-net.sock"
SERVICES = {b"E": "engine.sock", b"C": "ctl.sock"}
WORKERS = 8


async def copy(reader, writer):
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    writer.write_eof()


async def relay(client, backend):
    try:
        async with asyncio.TaskGroup() as group:
            group.create_task(copy(client[0], backend[1]))
            group.create_task(copy(backend[0], client[1]))
    except* OSError:
        pass  # A client may close before its peer finishes writing.


async def close(writer):
    writer.close()
    with contextlib.suppress(OSError):
        await writer.wait_closed()


async def bridge(reader, writer, connect):
    """Connect on demand so netd can be absent, started late or restarted."""
    try:
        backend = await connect()
        try:
            await relay((reader, writer), backend)
        finally:
            await close(backend[1])
    except OSError:
        pass
    finally:
        await close(writer)


async def open_vsock(port):
    transport = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
    transport.setblocking(False)
    try:
        await asyncio.get_running_loop().sock_connect(transport, (socket.VMADDR_CID_HOST, port))
        return await asyncio.open_connection(sock=transport)
    except BaseException:
        transport.close()
        raise


@contextlib.asynccontextmanager
async def listener(path, handler):
    """Bind explicitly. asyncio's path= form unlinks even a live socket."""
    if path.is_socket() and not path.is_symlink():
        try:
            _, active = await asyncio.open_unix_connection(path)
        except ConnectionRefusedError:
            path.unlink()
        else:
            await close(active)
            raise RuntimeError(f"MinIME socket already in use: {path}")

    connections = set()

    async def handle(reader, writer):
        task = asyncio.current_task()
        connections.add(task)
        try:
            await handler(reader, writer)
        finally:
            connections.discard(task)

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
        sock.bind(str(path))
        inode = path.stat().st_ino
        server = await asyncio.start_unix_server(handle, sock=sock)
        try:
            yield
        finally:
            server.close()
            # A client may keep its end open after muvm has already exited.
            for task in connections:
                task.cancel()
            await server.wait_closed()
            # Python 3.11/3.12 leave the socket behind when the server exits.
            with contextlib.suppress(FileNotFoundError):
                if path.lstat().st_ino == inode:
                    path.unlink()


@contextlib.asynccontextmanager
async def host_sockets(runtime, forwarding):
    public = runtime / "minime"
    public.mkdir(mode=0o700, exist_ok=True)
    if public.is_symlink() or public.stat().st_uid != os.getuid():
        raise RuntimeError(f"Expected a private MinIME directory: {public}")
    public.chmod(0o700)
    queue = asyncio.Queue(maxsize=WORKERS)

    async def admit_guest(reader, writer):
        try:
            queue.put_nowait((reader, writer))
        except asyncio.QueueFull:
            await close(writer)

    async def connect_engine(request):
        # The host cannot initiate vsock connections. Pick a waiting guest
        # channel, then tell it which guest-local Unix socket to open.
        async with asyncio.timeout(0.3):
            while True:
                reader, writer = await queue.get()
                if not reader.at_eof() and not writer.is_closing():
                    break
                await close(writer)
        try:
            writer.write(request)
            await writer.drain()
            return reader, writer
        except BaseException:
            await close(writer)
            raise

    async def netd(reader, writer):
        await bridge(reader, writer, lambda: asyncio.open_unix_connection(runtime / NETD))

    async with contextlib.AsyncExitStack() as stack:
        for port, handler in ((ENGINE_PORT, admit_guest), (NETD_PORT, netd)):
            await stack.enter_async_context(listener(forwarding / f"port-{port}", handler))
        for request, name in SERVICES.items():
            async def client(reader, writer, service=request):
                await bridge(reader, writer, lambda: connect_engine(service))

            await stack.enter_async_context(listener(public / name, client))
        try:
            yield
        finally:
            while not queue.empty():
                await close(queue.get_nowait()[1])


async def guest_worker(directory):
    while True:
        try:
            reader, writer = await open_vsock(ENGINE_PORT)
        except OSError:
            await asyncio.sleep(0.25)
            continue
        try:
            request = await reader.readexactly(1)
            if request in SERVICES:
                path = directory / SERVICES[request]
                await bridge(reader, writer, lambda: asyncio.open_unix_connection(path))
        except (asyncio.IncompleteReadError, OSError):
            pass
        finally:
            await close(writer)


async def guest_netd(reader, writer):
    # This direction is initiated by the guest engine, not a waiting worker.
    await bridge(reader, writer, lambda: open_vsock(NETD_PORT))


@contextlib.asynccontextmanager
async def child(*command, env):
    process = await asyncio.create_subprocess_exec(*command, env=env)
    try:
        yield process
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.terminate()
            await process.wait()
    if process.returncode != 0:
        raise RuntimeError(f"{command[0]} exited with status {process.returncode}")


async def proxy_host(engine, muvm, fex_image):
    runtime = Path(os.environ["XDG_RUNTIME_DIR"])
    with tempfile.TemporaryDirectory(prefix="minime-vm-", dir=runtime) as vm_runtime:
        env = os.environ.copy()
        env["XDG_RUNTIME_DIR"] = vm_runtime
        for name in ("DISPLAY", "WAYLAND_DISPLAY", "PULSE_SERVER"):
            env.pop(name, None)
        forwarding = Path(vm_runtime) / "krun" / "socket"
        forwarding.mkdir(parents=True)
        command = [muvm, "--gpu-mode", "software", "--mem=1024", "-i", "-e", "MINIME_E2E_BACKEND=cpu"]
        if fex_image is not None:
            command.extend(("-f", fex_image))
        for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "MINIME_ASAHI_BUNDLE",
                     "MINIME_ENGINE_DIR", "MINIME_E2E", "MINIME_E2E_DIR", "MINIME_E2E_LEARN",
                     "MINIME_E2E_THREADS", "MINIME_E2E_MS", "MINIME_DEBUG"):
            if env.get(name):
                command.extend(("-e", name))
        command.extend(("--", "/usr/bin/python3", "-I", str(Path(__file__).resolve()), "guest", engine))
        async with host_sockets(runtime, forwarding), child(*command, env=env) as process:
            await process.wait()


async def proxy_guest(engine):
    with tempfile.TemporaryDirectory(prefix="minime-guest-", dir=os.environ["XDG_RUNTIME_DIR"]) as runtime:
        env = dict(os.environ, XDG_RUNTIME_DIR=runtime)
        directory = Path(runtime) / "minime"
        async with listener(Path(runtime) / NETD, guest_netd), child(engine, env=env) as process:
            async with asyncio.timeout(60):
                while not all((directory / name).is_socket() for name in SERVICES.values()):
                    if process.returncode is not None:
                        raise RuntimeError(f"MinIME engine exited during startup: {process.returncode}")
                    await asyncio.sleep(0.05)
            async with asyncio.TaskGroup() as group:
                workers = [group.create_task(guest_worker(directory)) for _ in range(WORKERS)]
                await process.wait()
                for worker in workers:
                    worker.cancel()


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("side", choices=("host", "guest"))
    parser.add_argument("engine")
    parser.add_argument("--muvm", default="/usr/bin/muvm")
    parser.add_argument("--fex-image")
    args = parser.parse_args()
    os.umask(0o077)
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    try:
        if args.side == "host":
            await proxy_host(args.engine, args.muvm, args.fex_image)
        else:
            await proxy_guest(args.engine)
    except asyncio.CancelledError:
        pass


if __name__ == "__main__":
    asyncio.run(main())
