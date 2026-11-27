#!/usr/bin/env python3
"""Patch Enhanced Phone Projection 3.x's libautoreceiver_infobank.so for AA EV features.

Applies:
  1. SensorType_IsValid (0x144ec2): cmp r0,#20 -> cmp r0,#22
     so a type-23 SensorRequest parses instead of being dropped.
  2. handleSensorRequest default branch (0xbb29e): mvn.w r7,#8 -> mov.w r7,#0
     so registered sensors outside 1..21 get a SUCCESS reply instead of -9.
  3. SensorSource::reportDiagnosticsData (0xbb638): push.w -> b.w 0xb1972
     tail-branch into ProtocolEndpointBase::queueOutgoing.
  4. phdr[8] p_filesz / p_memsz (0x1c4110..0x1c4117): 0x153e -> 0x164c
     extends EP2's 9th PT_LOAD cave segment by +270 bytes (2 alignment zero
     bytes at 0x1c553e..0x1c553f + 268-byte Thumb-2 pre-hook at 0x1c5540..0x1c564b).
  5. nav_cave entry stub (0x1c414c): bl 0x1c490a -> bl 0x1c5540
     redirects into the Thumb-2 pre-hook at 0x1c5540, which formats 0x8006/0x8007
     navigation packets as "S <len> <hex>" / "P <len> <hex>" and invokes
     NavigationStatusCallbacks::navigationNextTurnCallback(..., turnEvent=0x21)
     via EP2's helper at 0x1c4888 before tail-branching to EP2's nav_bridge at
     0x1c490a.

Also writes the offset-verified lpatch recipe:
  packages/aa-ev-model/files/libautoreceiver_infobank.so.lpr
which verifies regions around each site while skipping EP2's 20 per-build
PC-relative literal-pool bytes at 0x1c4160..0x1c4173 written by livepatch do_apply.
"""

import hashlib
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_IN = ROOT / "private/car-current-ep30/libautoreceiver_infobank.so"
DEFAULT_OUT = ROOT / "dist/libautoreceiver_infobank.so"
DEFAULT_LPR = ROOT / "packages/aa-ev-model/files/libautoreceiver_infobank.so.lpr"

EP2_SIZE = 0x1C553E       # 1,856,830 bytes
PATCHED_SIZE = 0x1C564C   # 1,857,100 bytes (+270 bytes)
PAD_BYTES = PATCHED_SIZE - EP2_SIZE  # 270 bytes

QUEUE_OUTGOING = 0xB1972  # ProtocolEndpointBase::queueOutgoing(this, data, len)
CAVE_HELPER = 0x1C4888    # EP2 std::string builder + navigationNextTurnCallback wrapper
NAV_BRIDGE = 0x1C490A     # EP2 nav_bridge entry
TRAMP_ADDR = 0x1C5540     # 4-byte aligned Thumb-2 pre-hook start


def t16(hw: int) -> bytes:
    return struct.pack("<H", hw)


def t32(hw1: int, hw2: int) -> bytes:
    return struct.pack("<HH", hw1, hw2)


def encode_b_w(from_addr: int, to_addr: int) -> bytes:
    """Encode a Thumb-2 B.W (T4) at from_addr branching to to_addr."""
    offset = to_addr - (from_addr + 4)
    assert offset % 2 == 0 and -(1 << 24) <= offset < (1 << 24), hex(offset)
    x = (offset >> 1) & 0xFFFFFF
    s = (x >> 23) & 1
    i1, i2 = (x >> 22) & 1, (x >> 21) & 1
    j1, j2 = (i1 ^ s) ^ 1, (i2 ^ s) ^ 1
    hw1 = 0xF000 | (s << 10) | ((x >> 11) & 0x3FF)
    hw2 = 0x9000 | (j1 << 13) | (j2 << 11) | (x & 0x7FF)
    return t32(hw1, hw2)


def encode_bl(from_addr: int, to_addr: int) -> bytes:
    """Encode a Thumb-2 BL (T1) at from_addr calling to_addr."""
    offset = to_addr - (from_addr + 4)
    assert offset % 2 == 0 and -(1 << 24) <= offset < (1 << 24), hex(offset)
    x = (offset >> 1) & 0xFFFFFF
    s = (x >> 23) & 1
    i1, i2 = (x >> 22) & 1, (x >> 21) & 1
    j1, j2 = (i1 ^ s) ^ 1, (i2 ^ s) ^ 1
    hw1 = 0xF000 | (s << 10) | ((x >> 11) & 0x3FF)
    hw2 = 0xD000 | (j1 << 13) | (j2 << 11) | (x & 0x7FF)
    return t32(hw1, hw2)


def build_trampoline(base: int = TRAMP_ADDR) -> bytes:
    """Build the 268-byte Cortex-A9 Thumb-2 NAVDUMP 0x21 pre-hook."""
    code = bytearray()
    branches = []

    def add_bcc_skip(cond_hi: int) -> None:
        branches.append((len(code), cond_hi))
        code.extend(t16(cond_hi << 8))

    # push.w {r0-r10, lr}; sub.w sp, sp, #1224
    code += t32(0xE92D, 0x47FF)
    code += t32(0xF5AD, 0x6D99)
    # sub.w r4, r1, #0x8000; subs r4, #6; cmp r4, #1; bhi.n skip
    code += t32(0xF5A1, 0x4400)
    code += t16(0x3C06)
    code += t16(0x2C01)
    add_bcc_skip(0xD8)
    # Validate r0 != 0, r2 != 0, 0 < r3 <= 0x40000
    code += t16(0x2800)
    add_bcc_skip(0xD0)
    code += t16(0x2A00)
    add_bcc_skip(0xD0)
    code += t16(0x2B00)
    add_bcc_skip(0xDD)
    code += t32(0xF5B3, 0x2F80)
    add_bcc_skip(0xD8)
    # Load cb_obj = [r0, #44], fn_cb = [sp, #1272], fn_ctor = [sp, #1280], fn_dtor = [sp, #1284]
    code += t16(0x6AC5)
    code += t16(0x2D00)
    add_bcc_skip(0xD0)
    code += t32(0xF8DD, 0x64F8)
    code += t16(0x2E00)
    add_bcc_skip(0xD0)
    code += t32(0xF8DD, 0x7500)
    code += t16(0x2F00)
    add_bcc_skip(0xD0)
    code += t32(0xF8DD, 0x8504)
    code += t32(0xF1B8, 0x0F00)
    add_bcc_skip(0xD0)

    # r9 = r3 (original length); r10 = sp + 24 (buffer start)
    code += t32(0xEA4F, 0x0903)
    code += t32(0xF10D, 0x0A18)
    # Write 'S' or 'P' followed by ' '
    code += t16(0x2C00)
    code += t16(0xBF0C)
    code += t16(0x2053)
    code += t16(0x2050)
    code += t32(0xF80A, 0x0B01)
    code += t16(0x2020)
    code += t32(0xF80A, 0x0B01)

    # Decimal format r9 using Cortex-A9 safe umull + lsr #3 + mls (no udiv)
    code += t32(0xEA4F, 0x0009)
    code += t32(0xF10A, 0x010C)
    code += t16(0x460C)
    code += t32(0xF64C, 0x4CCD)
    code += t32(0xF6CC, 0x4CCC)
    dec_push_pos = len(code)
    code += t32(0xFBA0, 0x3E0C)
    code += t32(0xEA4F, 0x0EDE)
    code += t16(0x230A)
    code += t32(0xFB0E, 0x0313)
    code += t16(0x3330)
    code += t32(0xF801, 0x3D01)
    code += t32(0xEA4F, 0x000E)
    code += t16(0x2800)
    off_dec = (dec_push_pos - (len(code) + 4)) >> 1
    code += t16(0xD100 | (off_dec & 0xFF))

    dec_copy_pos = len(code)
    code += t32(0xF811, 0x3B01)
    code += t32(0xF80A, 0x3B01)
    code += t16(0x42A1)
    off_cpy = (dec_copy_pos - (len(code) + 4)) >> 1
    code += t16(0xD100 | (off_cpy & 0xFF))

    # Write ' ' and clamp hex byte count r9 = min(r9, 600)
    code += t16(0x2020)
    code += t32(0xF80A, 0x0B01)
    code += t32(0xF5B9, 0x7F16)
    code += t16(0xBFC8)
    code += t32(0xF44F, 0x7916)

    # Lowercase hex loop
    code += t32(0xEB02, 0x0409)
    hex_loop_pos = len(code)
    code += t32(0xF812, 0x3B01)
    code += t16(0x0918)
    code += t16(0x2809)
    code += t16(0xBF94)
    code += t16(0x3030)
    code += t16(0x3057)
    code += t32(0xF80A, 0x0B01)
    code += t32(0xF003, 0x000F)
    code += t16(0x2809)
    code += t16(0xBF94)
    code += t16(0x3030)
    code += t16(0x3057)
    code += t32(0xF80A, 0x0B01)
    code += t16(0x42A2)
    off_hex = (hex_loop_pos - (len(code) + 4)) >> 1
    code += t16(0xD100 | (off_hex & 0xFF))

    # Null-terminate and invoke 0x1c4888 with event=0x21
    code += t16(0x2000)
    code += t32(0xF88A, 0x0000)
    code += t32(0xF10D, 0x0018)
    code += t32(0xEBAA, 0x0100)
    code += t32(0xE9CD, 0x0100)
    code += t16(0x2000)
    code += t16(0x2121)
    code += t32(0xE9CD, 0x0102)
    code += t32(0xF06F, 0x0000)
    code += t32(0xE9CD, 0x0004)
    code += t16(0x4628)
    code += t16(0x4631)
    code += t16(0x463A)
    code += t16(0x4643)
    code += encode_bl(base + len(code), CAVE_HELPER)

    # Resolve skip branches to epilogue
    skip_pos = len(code)
    for pos, cond_hi in branches:
        off = (skip_pos - (pos + 4)) >> 1
        assert -128 <= off <= 127, (pos, off)
        code[pos : pos + 2] = t16((cond_hi << 8) | (off & 0xFF))

    # Epilogue: restore stack & registers, tail-branch to 0x1c490a
    code += t32(0xF50D, 0x6D99)
    code += t32(0xE8BD, 0x47FF)
    code += encode_b_w(base + len(code), NAV_BRIDGE)
    assert len(code) == 0x10C, len(code)
    return bytes(code)


TRAMPOLINE = build_trampoline()

# (offset, original bytes, patched bytes, description)
PATCHES = [
    (
        0x144EC2,
        bytes.fromhex("1428"),  # cmp r0, #20
        bytes.fromhex("1628"),  # cmp r0, #22 -> types 1..23 valid
        "SensorType_IsValid: accept sensor types 1..23",
    ),
    (
        0xBB29E,
        bytes.fromhex("6ff00807"),  # mvn.w r7, #8 (status = -9)
        bytes.fromhex("4ff00007"),  # mov.w r7, #0 (status = SUCCESS)
        "handleSensorRequest default: reply SUCCESS, not -9",
    ),
    (
        0xBB638,
        bytes.fromhex("2de9f041"),  # push.w {r4-r8, lr}
        encode_b_w(0xBB638, QUEUE_OUTGOING),
        "reportDiagnosticsData: tail-branch into queueOutgoing",
    ),
    (
        0x1C4110,
        struct.pack("<II", EP2_SIZE - 0x1C4000, EP2_SIZE - 0x1C4000),  # 0x153e, 0x153e
        struct.pack("<II", PATCHED_SIZE - 0x1C4000, PATCHED_SIZE - 0x1C4000),  # 0x164c, 0x164c
        "phdr[8] p_filesz/p_memsz: extend cave PT_LOAD from 0x153e to 0x164c",
    ),
    (
        0x1C414C,
        encode_bl(0x1C414C, NAV_BRIDGE),  # bl 0x1c490a (00f0ddfb)
        encode_bl(0x1C414C, TRAMP_ADDR),  # bl 0x1c5540 (01f0f8f9)
        "nav_cave entry stub: redirect bl 0x1c490a -> bl 0x1c5540",
    ),
    (
        TRAMP_ADDR,
        b"\x00" * len(TRAMPOLINE),
        TRAMPOLINE,
        "NAVDUMP 0x21 Thumb-2 pre-hook at 0x1c5540..0x1c564b (268 bytes)",
    ),
]

# Verify regions for libautoreceiver_infobank.so.lpr (deliberately excluding
# 0x1c4160..0x1c4173 where EP2's livepatch do_apply writes 5 per-build
# PC-relative offsets from scan_recv).
VERIFY_REGIONS = [
    (0x144EA0, 64),
    (0xBB280, 64),
    (0xBB620, 64),
    (0xB1960, 64),
    (0x1C4000, 352),   # relocated phdrs (0x1c4000..0x1c411f) + entry stub (0x1c4120..0x1c415f)
    (0x1C4174, 5066),  # "navbridge1" + static cave body (0x1c4174..0x1c553d)
    (0x1C553E, 270),   # 2-byte alignment pad + 268-byte pre-hook (0x1c553e..0x1c564b)
]


def objdump_verify(data: bytes) -> None:
    """Verify key instructions via /usr/bin/objdump without requiring capstone."""
    with tempfile.NamedTemporaryFile(suffix=".bin") as tmp:
        tmp.write(data)
        tmp.flush()
        # Check b.w 0xb1972 at 0xbb638
        out1 = subprocess.run(
            [
                "/usr/bin/objdump", "-D", "-b", "binary", "-m", "arm", "-M", "force-thumb",
                "--start-address=0xbb638", "--stop-address=0xbb63c", tmp.name,
            ],
            capture_output=True, text=True, check=True,
        ).stdout
        assert "0xb1972" in out1, out1

        # Check bl 0x1c5540 at 0x1c414c
        out2 = subprocess.run(
            [
                "/usr/bin/objdump", "-D", "-b", "binary", "-m", "arm", "-M", "force-thumb",
                "--start-address=0x1c414c", "--stop-address=0x1c4150", tmp.name,
            ],
            capture_output=True, text=True, check=True,
        ).stdout
        assert "0x1c5540" in out2, out2

        # Check trampoline at 0x1c5540..0x1c564c has no UNDEFINED instructions
        # and ends with b.w 0x1c490a
        out3 = subprocess.run(
            [
                "/usr/bin/objdump", "-D", "-b", "binary", "-m", "arm", "-M", "force-thumb",
                "--start-address=0x1c5540", "--stop-address=0x1c564c", tmp.name,
            ],
            capture_output=True, text=True, check=True,
        ).stdout
        assert "UNDEFINED" not in out3, out3
        assert "0x1c4888" in out3 and "0x1c490a" in out3, out3


def write_lpr(padded_orig: bytes, patched: bytes, lpr_path: Path) -> None:
    """Write the lpatch recipe (.lpr) for EP2's libautoreceiver_infobank.so."""
    lines = [
        "# lpatch recipe for Enhanced Phone Projection 3.x libautoreceiver_infobank.so",
        "# Requires the 1,856,830-byte EP2 library to be zero-padded by +270 bytes",
        "# (to 1,857,100 bytes) before running lpatch check / lpatch apply.",
        "# Deliberately skips 0x1c4160..0x1c4173 (EP2 do_apply per-build literal pool).",
        "id libautoreceiver_infobank",
        "file /system/lib/libautoreceiver_infobank.so",
        "",
    ]
    for off, length in VERIFY_REGIONS:
        b_md5 = hashlib.md5(padded_orig[off : off + length]).hexdigest()
        a_md5 = hashlib.md5(patched[off : off + length]).hexdigest()
        lines.append(f"verify {off:#x} {length} {b_md5} {a_md5}")
    lines.append("")
    for off, _old, new, desc in PATCHES:
        lines.append(f"# {desc}")
        lines.append(f"patch {off:#x} {new.hex()}")
    lines.append("")
    lpr_path.parent.mkdir(parents=True, exist_ok=True)
    lpr_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_IN
    dst = Path(sys.argv[2]) if len(sys.argv) > 2 else DEFAULT_OUT
    lpr = Path(sys.argv[3]) if len(sys.argv) > 3 else DEFAULT_LPR

    raw = src.read_bytes()
    if len(raw) != EP2_SIZE:
        print(f"FATAL: expected EP2 library size {EP2_SIZE} ({EP2_SIZE:#x}), got {len(raw)}")
        return 1

    e_phoff, = struct.unpack_from("<I", raw, 0x1C)
    e_phnum, = struct.unpack_from("<H", raw, 0x2C)
    if e_phoff != 0x1C4000 or e_phnum != 9 or raw[0x1C4174:0x1C417E] != b"navbridge1":
        print("FATAL: input is not an EP2-patched libautoreceiver_infobank.so (missing navbridge1 cave)")
        return 1

    padded_orig = raw + (b"\x00" * PAD_BYTES)
    data = bytearray(padded_orig)

    for off, old, _new, _desc in PATCHES:
        cur = bytes(data[off : off + len(old)])
        if cur != old:
            print(
                f"FATAL: bytes at {off:#x} are {cur.hex()}, expected {old.hex()}."
            )
            return 1

    for off, old, new, _desc in PATCHES:
        data[off : off + len(old)] = new

    allowed = {
        i for off, old, _new, _d in PATCHES for i in range(off, off + len(old))
    }
    diffs = [i for i in range(len(padded_orig)) if data[i] != padded_orig[i]]
    if not diffs or not set(diffs) <= allowed:
        print("FATAL: changed bytes are not exactly the intended sites.")
        return 1

    final = bytes(data)
    objdump_verify(final)

    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(final)
    write_lpr(padded_orig, final, lpr)

    print(f"input : {src} ({len(raw)} bytes, md5 {hashlib.md5(raw).hexdigest()})")
    print(f"output: {dst} ({len(final)} bytes, md5 {hashlib.md5(final).hexdigest()})")
    print(f"recipe: {lpr}")
    print("OK: objdump verified queueOutgoing tail-branch and Cortex-A9 Thumb-2 NAVDUMP pre-hook.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
