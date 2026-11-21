"""Single-disk, fully tiled ZIP reader. No input path is opened on disk."""
import io
import re
import stat
import struct
import unicodedata
import zipfile
import zlib
from .errors import Reject

MIB = 1024 * 1024
LOCAL = struct.Struct("<4s5H3I2H")
CENTRAL = struct.Struct("<4s6H3I5H2I")
END = struct.Struct("<4s4H2IH")


def checked(condition, code="ZIP_STRUCTURE"):
    if not condition:
        raise Reject(code)


def name_for(raw, flags):
    try:
        name = raw.decode("utf-8" if flags & 0x800 else "cp437")
    except UnicodeError:
        raise Reject("ZIP_NAME_INVALID") from None
    name = name.replace("\\", "/")
    checked(0 < len(raw) <= 255 and not name.startswith("/") and not re.match(r"^[A-Za-z]:", name)
            and not any(unicodedata.category(c) == "Cc" for c in name)
            and all(s not in ("", ".", "..") for s in name.removesuffix("/").split("/")), "ZIP_NAME_INVALID")
    return name


def extras(data):
    seen = set()
    pos = 0
    while pos < len(data):
        checked(pos + 4 <= len(data))
        kind, size = struct.unpack_from("<HH", data, pos)
        pos += 4
        checked(pos + size <= len(data) and kind not in seen and kind not in (0x0001, 0x7075, 0x9901))
        seen.add(kind)
        pos += size


def unpack_content(raw, method, size, crc):
    if method == 0:
        checked(len(raw) == size, "ZIP_LFH_CD_MISMATCH")
        result = bytes(raw)
    else:
        decoder = zlib.decompressobj(-15)
        out = bytearray()
        try:
            for p in range(0, len(raw), 65536):
                out.extend(decoder.decompress(raw[p:p + 65536], size - len(out) + 1))
                checked(len(out) <= size and not decoder.unconsumed_tail, "ZIP_BOMB")
            checked(decoder.eof and not decoder.unused_data)
        except zlib.error:
            raise Reject("ZIP_STRUCTURE") from None
        result = bytes(out)
    checked(len(result) == size and zlib.crc32(result) == crc, "ZIP_LFH_CD_MISMATCH")
    return result


def read_zip(data):
    checked(len(data) <= 500 * MIB, "OVERSIZE")
    tail = data[-65557:]
    checked(tail.count(b"PK\x05\x06") == 1, "ZIP_MULTIPLE_EOCD" if tail.count(b"PK\x05\x06") > 1 else "ZIP_STRUCTURE")
    eocd = len(data) - len(tail) + tail.index(b"PK\x05\x06")
    checked(eocd + END.size == len(data) and data.startswith(b"PK\x03\x04"), "ZIP_NOT_TILED")
    _, disk, cd_disk, on_disk, count, cd_size, cd_start, comment = END.unpack_from(data, eocd)
    checked(not disk and not cd_disk and not comment and on_disk == count)
    checked(cd_start + cd_size == eocd, "ZIP_NOT_TILED")
    checked(0 < count <= 10000, "LIMIT_EXCEEDED")
    pos = cd_start
    keys, records, anomalies, total = set(), [], set(), 0
    for _ in range(count):
        checked(pos + CENTRAL.size <= eocd)
        sig, made, version, flags, method, tm, dt, crc, packed, size, nn, ne, nc, start, _, attr, offset = CENTRAL.unpack_from(data, pos)
        checked(sig == b"PK\x01\x02" and not start)
        checked(not flags & 1, "ZIP_ENCRYPTED")
        checked(method in (0, 8), "ZIP_METHOD")
        # Some producers set compression-option bits on every entry, including
        # stored mimetype. Accept the advisory bits only for a stream fully
        # verified using its actual method, length, checksum and second reader.
        checked(not flags & ~0x81e)
        if flags & 0x10 or (method == 0 and flags & 6):
            anomalies.add("ZIP_COMPRESSION_HINTS")
        pos += CENTRAL.size
        end = pos + nn + ne + nc
        checked(end <= eocd)
        raw = data[pos:pos + nn]
        name = name_for(raw, flags)
        extras(data[pos + nn:pos + nn + ne])
        pos = end
        if b"\\" in raw:
            anomalies.add("ZIP_BACKSLASH_NORMALISED")
        key = unicodedata.normalize("NFC", name.rstrip("/")).casefold()
        checked(key not in keys, "ZIP_NAME_COLLISION")
        keys.add(key)
        mode = stat.S_IFMT(attr >> 16)
        checked(mode in (0, stat.S_IFREG, stat.S_IFDIR) and (mode != stat.S_IFDIR or name.endswith("/")), "ZIP_NAME_INVALID")
        checked(not name.endswith("/") or size == 0, "ZIP_STRUCTURE")
        total += size
        checked(size <= 100 * MIB and total <= 1024 * MIB and (size <= MIB or size <= 100 * packed), "ZIP_BOMB")
        records.append((offset, raw, name, flags, method, crc, packed, size, version, tm, dt))
    checked(pos == eocd and bool(records))
    # Independent central-directory interpretation, including its decoding of names.
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as second:
            if "ZIP_COMPRESSION_HINTS" in anomalies:
                for info in second.infolist():
                    if info.flag_bits & 0x10 or (info.compress_type==0 and info.flag_bits & 6):
                        with second.open(info) as f:
                            count_read=0
                            while chunk:=f.read(65536):
                                count_read+=len(chunk)
                                checked(count_read<=info.file_size,"ZIP_BOMB")
                            checked(count_read==info.file_size,"ZIP_PARSER_DISAGREE")
            observed = [(i.orig_filename.replace("\\", "/"), i.compress_size, i.file_size, i.CRC, i.header_offset) for i in second.infolist()]
        checked(observed == [(r[2], r[6], r[7], r[5], r[0]) for r in records], "ZIP_PARSER_DISAGREE")
    except (zipfile.BadZipFile, ValueError, UnicodeError, NotImplementedError):
        raise Reject("ZIP_PARSER_DISAGREE") from None
    entries = {}
    records.sort(key=lambda r: r[0])
    checked(records[0][0] == 0, "ZIP_NOT_TILED")
    for index, (offset, raw, name, flags, method, crc, packed, size, version, tm, dt) in enumerate(records):
        boundary = records[index + 1][0] if index + 1 < count else cd_start
        checked(offset + LOCAL.size <= boundary, "ZIP_NOT_TILED")
        sig, lv, lf, lm, lt, ld, lc, lp, ls, nn, ne = LOCAL.unpack_from(data, offset)
        start = offset + LOCAL.size
        payload = start + nn + ne
        end = payload + packed
        checked(end <= boundary, "ZIP_NOT_TILED")
        checked(sig == b"PK\x03\x04" and (lv, lf, lm, lt, ld) == (version, flags, method, tm, dt)
                and data[start:start + nn] == raw, "ZIP_LFH_CD_MISMATCH")
        extras(data[start + nn:payload])
        if flags & 8:
            checked((lc, lp, ls) in ((0, 0, 0), (crc, packed, size)), "ZIP_LFH_CD_MISMATCH")
            descriptor = data[end:boundary]
            checked(descriptor in (struct.pack("<III", crc, packed, size), struct.pack("<4sIII", b"PK\x07\x08", crc, packed, size)), "ZIP_LFH_CD_MISMATCH")
        else:
            checked((lc, lp, ls) == (crc, packed, size), "ZIP_LFH_CD_MISMATCH")
            checked(end == boundary, "ZIP_NOT_TILED")
        entries[name] = unpack_content(memoryview(data)[payload:end], method, size, crc)
    if records[0][2] != "mimetype" or records[0][4] != 0 or entries.get("mimetype") != b"application/epub+zip":
        anomalies.add("MIMETYPE_ANOMALY")
    return entries, sorted(anomalies)
