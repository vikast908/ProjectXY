"""Exercise Electron's real Node transport and supervisor probe with a fake brain."""
import asyncio
from pathlib import Path
import sys

NODE = """
const Connection = require('./overlay/core-connection');
const link = new Connection(m => {
  if (m.type === 'memory_state') {
    link.send({type:'text', text:'test', requestId:'bridge'});
  }
  if (m.type === 'ack' && !m.ok) process.exit(2);
  if (m.type === 'answer' && m.text === 'offline response') process.exit(0);
});
link.connect();
setTimeout(() => process.exit(3), 6000);
"""


async def main():
    from scratch_core import scratch_core
    root = Path(__file__).resolve().parents[1]
    async with scratch_core() as endpoint:
        for cmd in ([sys.executable, "scripts/core_health.py"], ["node", "-e", NODE]):
            proc = await asyncio.create_subprocess_exec(*cmd, cwd=root)
            if await proc.wait():
                raise RuntimeError(f"{cmd[0]} failed against {endpoint.name}")
    print("Authenticated probe and Node transport passed.")


if __name__ == "__main__":
    asyncio.run(main())
