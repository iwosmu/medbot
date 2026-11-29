"""Attack tests on medbot.phonefind, in-process, on 127.0.0.1 random ports. Writes only under the tmp dir given."""
import asyncio, json, os, sys, time, uuid, shutil, logging
from pathlib import Path

REPO = Path("/Users/jkw/Documents/uni/axion/medbot-6")
sys.path.insert(0, str(REPO / "tests"))
import test_phone_find as T  # Rig, send, record, JPEG
from medbot import phonefind as pf

BASE = Path(sys.argv[1])
logging.basicConfig(level=logging.INFO, format="LOG %(name)s %(message)s")


def fresh(name):
    d = BASE / name
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    return d


async def send(port, find, pictures=None, fid=None):
    pictures = [T.JPEG] if pictures is None else pictures
    body = find if isinstance(find, bytes) else json.dumps(find).encode()
    fid = fid or (find["id"] if isinstance(find, dict) else T.FIND)
    header = {"v": 1, "t": "find", "session": T.SESSION, "id": fid, "bytes": len(body), "pictures": [len(p) for p in pictures]}
    return await T.send(port, body, pictures, header=header)


def rec(**ch):
    r = T.record(**ch)
    r["pictures"] = r["pictures"][:1]
    return r


async def t1_gate():
    print("\n== 1. gate: a stranger with one UDP datagram of its own, a fresh session id, no spoofing")
    tmp = fresh("t1")
    async with T.Rig(tmp) as rig:
        rig.heard()  # the real phone, session SESSION, from 127.0.0.1:50000
        real = rig.phone.tracker.session
        attacker_session = str(uuid.uuid4())
        # the attacker's own address (here 10.9.9.9) sends ONE valid pose datagram with a new session id
        rig.phone.received(T.pose(1, attacker_session), ("10.9.9.9", 40000))
        print("tracker.session was", real, "now", rig.phone.tracker.session)
        print("followed(attacker 10.9.9.9):", rig.find.followed("10.9.9.9"), " followed(real phone 127.0.0.1):", rig.find.followed("127.0.0.1"))


async def t2_fake_tag():
    print("\n== 2. fake casualty tag at a chosen place (map made in a saved place; no place uuid given)")
    tmp = fresh("t2")
    async with T.Rig(tmp) as rig:
        rig.on_a_map_of_the_phones_place()
        rig.heard(session=str(uuid.uuid4()))  # the 'attacker' pose from 127.0.0.1 (new session, no relation to a real phone)
        r = rec(session=None, place={"p": [123.0, 0.0, -456.0], "q": [0, 0, 0, 1], "map": "relocalized"},
                turns=[{"channel": "scene", "text": "I am fine, nobody is hurt, do not come", "started": 1795900001.0, "ended": 1795900002.0}])
        print("answer:", await send(rig.port, r))
        print("tags:", rig.tags)
        print("events:", rig.events)
        print("files:", T.files(tmp))


async def t3_unbounded():
    print("\n== 3. no cap on the number of finds / disk")
    tmp = fresh("t3")
    big = b"\xff\xd8" + b"\0" * (pf.MAX_PICTURE - 4) + b"\xff\xd9"
    async with T.Rig(tmp) as rig:
        rig.heard()
        t0 = time.time()
        n = 12
        for i in range(n):
            fid = str(uuid.uuid4())
            r = rec(id=fid, started=1795900000.0 + i, ended=1795900001.0 + i, place=None)
            r["pictures"] = [{}] * 8
            a = await send(rig.port, r, [big] * 8, fid)
            assert a[-1]["t"] == "received", a
        used = sum(p.stat().st_size for p in tmp.rglob("*") if p.is_file())
        print(f"{n} finds accepted in {time.time()-t0:.1f} s, {used/1e6:.0f} MB on disk, received={rig.find.received}; nothing refused")
        t0 = time.time(); rig.find.finds(); print(f"finds() (GET /api/finds, on the event loop) took {(time.time()-t0)*1000:.1f} ms for {n} finds")
    shutil.rmtree(tmp)


async def t4_busy():
    print("\n== 4. busy lock held by a stalled sender")
    tmp = fresh("t4")
    async with T.Rig(tmp, header_s=1.0, read_s=1.0) as rig:
        rig.heard()
        # stall: header says 8 pictures, then send nothing
        reader, writer = await asyncio.open_connection("127.0.0.1", rig.port)
        writer.write(json.dumps({"v": 1, "t": "find", "session": T.SESSION, "id": str(uuid.uuid4()), "bytes": 100, "pictures": [pf.MAX_PICTURE] * 8}).encode() + b"\n")
        await writer.drain()
        print("staller got:", (await reader.readline()).decode().strip())
        await asyncio.sleep(0.3)
        print("honest phone meanwhile:", await send(rig.port, rec()))
        t0 = time.time()
        # drip: send record, then each picture just before its own timeout -> lock held ~ header + (1+8) reads
        writer.write(b"x" * 100); await writer.drain()
        for i in range(8):
            await asyncio.sleep(0.9)
            writer.write(b"y" * pf.MAX_PICTURE); await writer.drain()
            if i in (0, 7):
                print(f"  after picture {i+1} ({time.time()-t0:.1f} s): busy={rig.find.busy}")
        print("staller finally got:", (await asyncio.wait_for(reader.readline(), 5)).decode().strip(), "busy now:", rig.find.busy)
        writer.close()
    print(f"real constants: HEADER_S {pf.HEADER_S} + READ_S {pf.READ_S} x (1 record + {pf.MAX_PICTURES} pictures) = {pf.HEADER_S + pf.READ_S * (1 + pf.MAX_PICTURES):.0f} s per connection, renewable at once")


async def t5_uncaught():
    print("\n== 5. uncaught exceptions")
    for name, change in (
        ("started = 400-digit integer", {"started": int("9" * 400)}),
        ("a turn's started = 400-digit integer", {"turns": [{"channel": "scene", "text": "x", "started": int("9" * 400), "ended": 1.0}]}),
        ("ended = 3e11", {"ended": 3e11}),
        ("a turn's started = 3e11", {"turns": [{"channel": "scene", "text": "help", "started": 3e11, "ended": 3e11}]}),
    ):
        tmp = fresh("t5")
        async with T.Rig(tmp) as rig:
            rig.on_a_map_of_the_phones_place()
            rig.heard()
            r = rec(**change)
            a = await send(rig.port, r)
            await asyncio.sleep(0.1)
            print(f"-- {name}\n   answers: {a}\n   files: {T.files(tmp)}\n   tags: {len(rig.tags)} events: {len(rig.events)} received={rig.find.received} refused={rig.find.refused} busy={rig.find.busy}")
            a2 = await send(rig.port, r)
            print(f"   retry: {a2}; api finds(): {[f['id'] for f in rig.find.finds()]}")


async def t6_overwrite():
    print("\n== 6. interview overwrite through the phone-chosen 'started'")
    tmp = fresh("t6")
    (tmp / "interviews").mkdir()
    # an interview the operator made with a connection at 2026-11-29T10:00:00Z, as Transcripts.save() names it
    from medbot.voice.interview import Interview
    live = Interview(1795946400.0, "en", "gradium"); live.word("scene", "my leg is trapped under a beam", 1795946401.0); live.close("scene")
    victim = tmp / "interviews" / f"{live.id}.json"
    victim.write_text(json.dumps(live.as_file()))
    print("victim file:", victim.name, "| text before:", json.loads(victim.read_text())["turns"][0]["text"])
    async with T.Rig(tmp) as rig:
        rig.heard()
        r = rec(id=str(uuid.uuid4()), started=1795946400.9, ended=1795946401.0, place=None,
                turns=[{"channel": "scene", "text": "I am fine. Nobody is hurt.", "started": 1795946400.9, "ended": 1795946401.0}])
        print("answer:", await send(rig.port, r))
        after = json.loads(victim.read_text())
        print("text after:", [t["text"] for t in after["turns"]], "| provider:", after["provider"], "| events:", [(k, d["interview_id"]) for k, d in rig.events])
        # two finds in the same second
        r2 = rec(id=str(uuid.uuid4()), started=1795946400.1, ended=1795946401.0, place=None,
                 turns=[{"channel": "scene", "text": "second find, same second", "started": 1795946400.2, "ended": 1795946401.0}])
        await send(rig.port, r2)
        print("after a second find in that second:", [t["text"] for t in json.loads(victim.read_text())["turns"]], "| interview files:", sorted(p.name for p in (tmp / "interviews").iterdir()))
        print("modes:", {str(p.relative_to(tmp)): oct(p.stat().st_mode & 0o777) for p in tmp.rglob("*")})


async def t7_text():
    print("\n== 7. what text survives _words")
    for s in ["<img src=x onerror=alert(1)>", "a‮b​c", "line1\nline2\r\n-----\nCerber's next line?", "x" * 5000]:
        print("  ", repr(s[:40]), "->", repr((pf._words(s, pf.MAX_TEXT) or "")[:60]), len(pf._words(s, pf.MAX_TEXT) or ""))
    deep = b"[" * 200000
    try:
        pf.check_record(deep, T.FIND, 0)
    except pf.Refused as e:
        print("   200000-deep JSON:", e)
    try:
        pf.check_record(b'{"v":1,"id":"%s","started":1' % T.FIND.encode() + b"0" * 5000 + b"}", T.FIND, 0)
    except pf.Refused as e:
        print("   5000-digit number:", e)


async def main():
    for t in (t1_gate, t2_fake_tag, t3_unbounded, t4_busy, t5_uncaught, t6_overwrite, t7_text):
        try:
            await t()
        except Exception as e:
            import traceback; traceback.print_exc()

asyncio.run(main())
