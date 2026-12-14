"""List, extract and write PlayStation PSARC archives (v1.x, zlib blocks).

    python psarc.py list <archive.psarc>
    python psarc.py extract <archive.psarc> <output dir> [glob ...]
"""

import fnmatch
import hashlib
import struct
import sys
import zlib
from pathlib import Path


class Psarc:
    def __init__(self, path):
        self.file = open(path, "rb")
        header = self.file.read(32)
        magic, major, minor, compression, toc_length, entry_size, entry_count, block_size, flags = (
            struct.unpack(">4sHH4sIIIII", header)
        )
        if magic != b"PSAR":
            raise ValueError(f"{path}: not a PSARC archive")
        if compression != b"zlib":
            raise ValueError(f"{path}: unsupported compression {compression!r}")
        self.version = (major, minor)
        self.block_size = block_size
        self.flags = flags

        toc = self.file.read(toc_length - 32)
        self.entries = []
        for i in range(entry_count):
            raw = toc[i * entry_size:(i + 1) * entry_size]
            md5 = raw[:16]
            block_index = struct.unpack(">I", raw[16:20])[0]
            length = int.from_bytes(raw[20:25], "big")
            offset = int.from_bytes(raw[25:30], "big")
            self.entries.append({"md5": md5, "block": block_index, "length": length, "offset": offset})

        width = 2 if block_size <= 0x10000 else 3 if block_size <= 0x1000000 else 4
        table = toc[entry_count * entry_size:]
        self.block_sizes = [int.from_bytes(table[i:i + width], "big") for i in range(0, len(table) - width + 1, width)]

        manifest = self.read_entry(self.entries[0]).decode("utf-8", "replace")
        names = [line for line in manifest.replace("\r", "").split("\n") if line]
        self.files = {}
        for name, entry in zip(names, self.entries[1:]):
            self.files[name] = entry
            if hashlib.md5(name.upper().encode() if flags & 1 else name.encode()).digest() != entry["md5"]:
                entry["md5_mismatch"] = True

    def read_entry(self, entry):
        remaining = entry["length"]
        self.file.seek(entry["offset"])
        block = entry["block"]
        out = bytearray()
        while remaining > 0:
            stored = self.block_sizes[block] or self.block_size
            data = self.file.read(stored)
            if stored < self.block_size or (stored == self.block_size and data[:1] == b"\x78"):
                try:
                    data = zlib.decompress(data)
                except zlib.error:
                    pass
            data = data[:remaining]
            out += data
            remaining -= len(data)
            block += 1
        return bytes(out)


COMPRESSED_SUFFIXES = (".xml", ".chc", ".txt")


def write_psarc(path, files, block_size=0x10000):
    """Writes a PSARC 1.4 archive laid out like the game's own packs: case-insensitive paths,
    zlib blocks for text and catalog files, media stored raw.

    files: list of (archive path, bytes or filesystem path)."""
    names = [name for name, _ in files]
    sources = [("/manifest", "\n".join(names).encode())] + list(files)
    entry_count = len(sources)
    entry_size = 30

    # Block plan: every file starts on a fresh block. Pass 1 only measures, pass 2 writes.
    def blocks_of(name, source):
        data_file = None
        if isinstance(source, (bytes, bytearray)):
            length = len(source)
        else:
            data_file = open(source, "rb")
            length = Path(source).stat().st_size
        compress = name == "/manifest" or name.lower().endswith(COMPRESSED_SUFFIXES)
        for start in range(0, length, block_size):
            chunk = source[start:start + block_size] if data_file is None else data_file.read(block_size)
            stored = chunk
            if compress:
                packed = zlib.compress(chunk, 9)
                if len(packed) < len(chunk):
                    stored = packed
            yield len(chunk), stored
        if data_file:
            data_file.close()

    sizes = []
    lengths = []
    for name, source in sources:
        length = 0
        file_sizes = []
        for raw_len, stored in blocks_of(name, source):
            length += raw_len
            # A full-size raw block is recorded as 0, as in the shipped archives.
            file_sizes.append(0 if len(stored) == block_size else len(stored))
        sizes.append(file_sizes)
        lengths.append(length)

    total_blocks = sum(len(s) for s in sizes)
    toc_length = 32 + entry_count * entry_size + total_blocks * 2
    with open(path, "wb") as out:
        out.write(struct.pack(">4sHH4sIIIII", b"PSAR", 1, 4, b"zlib", toc_length, entry_size,
                              entry_count, block_size, 1))
        block_index = 0
        offset = toc_length
        entries = bytearray()
        for (name, _), file_sizes, length in zip(sources, sizes, lengths):
            md5 = bytes(16) if name == "/manifest" else hashlib.md5(name.upper().encode()).digest()
            entries += md5 + struct.pack(">I", block_index) + length.to_bytes(5, "big") + offset.to_bytes(5, "big")
            block_index += len(file_sizes)
            offset += sum(s or block_size for s in file_sizes)
        out.write(entries)
        out.write(b"".join(struct.pack(">H", s) for file_sizes in sizes for s in file_sizes))
        for name, source in sources:
            for _, stored in blocks_of(name, source):
                out.write(stored)


def main(argv):
    if len(argv) < 3 or argv[1] not in ("list", "extract"):
        print(__doc__)
        return 2
    archive = Psarc(argv[2])
    if argv[1] == "list":
        for name, entry in archive.files.items():
            print(f"{entry['length']:>14} {name}")
        return 0
    out_dir = Path(argv[3])
    patterns = argv[4:] or ["*"]
    for name, entry in archive.files.items():
        if not any(fnmatch.fnmatchcase(name.lower(), p.lower()) for p in patterns):
            continue
        target = out_dir / name.lstrip("/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(archive.read_entry(entry))
        print(f"{entry['length']:>14} {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
