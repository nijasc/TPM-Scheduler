#!/usr/bin/env python3
"""Cut a tall picture into parts that can be looked at.

The pictures CI makes of every page of the dashboard (branch "dashboard-pages", see
tests/browser/layout.test.js) are as tall as the page: a phone's can be ten thousand pixels
high, and shown whole its text is too small to read. This cuts one into parts of a given
height, and can take every second (or third) pixel of a picture that was made at twice the
size. Standard library only (zlib and struct): no picture library is needed.

    tools/cut_png.py IN.png OUT_PREFIX MAX_HEIGHT [EVERY_NTH_PIXEL]

writes OUT_PREFIX-1.png, OUT_PREFIX-2.png, ... For example, for all pictures of the branch:

    git ls-tree -r --name-only origin/dashboard-pages shots | while read name; do
      git show "origin/dashboard-pages:$name" > "/tmp/shots/$(basename "$name")"; done
    tools/cut_png.py /tmp/shots/one-overview-desktop.png /tmp/cut/one-overview-desktop 900
    tools/cut_png.py /tmp/shots/one-overview-phone.png /tmp/cut/one-overview-phone 1500 2

Reads 8-bit RGB and RGBA pictures without interlacing, which is what Chromium writes.
"""
import struct, sys, zlib

def read(path):
    data = open(path, 'rb').read()
    assert data[:8] == b'\x89PNG\r\n\x1a\n'
    at, chunks, idat = 8, {}, []
    while at < len(data):
        size, kind = struct.unpack('>I4s', data[at:at + 8])
        body = data[at + 8:at + 8 + size]
        if kind == b'IDAT': idat.append(body)
        else: chunks[kind] = body
        at += 12 + size
    width, height, depth, colour, _, _, interlace = struct.unpack('>IIBBBBB', chunks[b'IHDR'])
    assert depth == 8 and interlace == 0 and colour in (2, 6), (depth, colour, interlace)
    bpp = 3 if colour == 2 else 4
    raw = zlib.decompress(b''.join(idat))
    stride = width * bpp
    rows, prev = [], bytearray(stride)
    pos = 0
    for _ in range(height):
        kind = raw[pos]; line = bytearray(raw[pos + 1:pos + 1 + stride]); pos += 1 + stride
        if kind == 1:
            for i in range(bpp, stride): line[i] = (line[i] + line[i - bpp]) & 255
        elif kind == 2:
            for i in range(stride): line[i] = (line[i] + prev[i]) & 255
        elif kind == 3:
            for i in range(stride):
                left = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif kind == 4:
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0; b = prev[i]; c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c; pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else (b if pb <= pc else c))) & 255
        rows.append(line); prev = line
    return width, height, bpp, rows

def write(path, width, bpp, rows):
    def chunk(kind, body): return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body) & 0xffffffff)
    raw = b''.join(b'\x00' + bytes(row) for row in rows)
    open(path, 'wb').write(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, len(rows), 8, 2 if bpp == 3 else 6, 0, 0, 0))
                           + chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))

def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    source, prefix, most = sys.argv[1], sys.argv[2], int(sys.argv[3])
    scale = int(sys.argv[4]) if len(sys.argv) > 4 else 1
    width, height, bpp, rows = read(source)
    if scale > 1:       # every "scale"-th pixel: enough to read a page by
        rows = [bytearray(b''.join(bytes(row[x * bpp:x * bpp + bpp]) for x in range(0, width, scale))) for row in rows[::scale]]
        width = (width + scale - 1) // scale; height = len(rows)
    part = 0
    for top in range(0, height, most):
        part += 1
        write('%s-%d.png' % (prefix, part), width, bpp, rows[top:top + most])
    print(source.split('/')[-1], width, height, part)

if __name__ == '__main__':
    main()
