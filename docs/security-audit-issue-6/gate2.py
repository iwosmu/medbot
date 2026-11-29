import asyncio, sys, uuid
from pathlib import Path
sys.path.insert(0, "/Users/jkw/Documents/uni/axion/medbot-6/tests")
import test_phone_find as T

async def main():
    async with T.Rig(Path(sys.argv[1]) / "g2") as rig:
        rig.phone.received(T.pose(1), ("192.168.2.50", 50000))          # the real phone
        rig.phone.received(T.pose(1, str(uuid.uuid4())), ("192.168.2.66", 40000))  # a stranger, its own address, a new session
        for seq in range(2, 40):
            rig.phone.received(T.pose(seq), ("192.168.2.50", 50000))    # the real phone keeps sending
        print("real phone followed after it kept sending:", rig.find.followed("192.168.2.50"), "| stranger:", rig.find.followed("192.168.2.66"), "| tracker.late:", rig.phone.tracker.late)
    async with T.Rig(Path(sys.argv[1]) / "g3") as rig:
        rig.phone.received(T.pose(1), ("192.168.2.50", 50000))
        rig.phone.received(T.pose(1), ("192.168.2.66", 40000))           # a stranger replays one sniffed datagram (same session, same seq)
        print("stranger that replays a sniffed pose datagram, followed:", rig.find.followed("192.168.2.66"), "| real phone still followed:", rig.find.followed("192.168.2.50"), "| session unchanged:", rig.phone.tracker.session == T.SESSION.lower())
asyncio.run(main())
