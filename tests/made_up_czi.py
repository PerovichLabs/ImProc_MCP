"""
A made-up Zeiss .czi file whose image is stored with more pixels than the camera had, as the calculated image of a
localization microscope (PALM) is. The file states the size of a camera pixel, so the size of a pixel of the image is
smaller: ImProc before 1.4.1 gives the image the size of the camera pixel, and a scale bar that is too long.

    python tests/made_up_czi.py <file.czi>

writes one image of 320 x 320 pixels, 16 bits, that covers 32 x 32 camera pixels of 0.1 um: a pixel of the image is
0.01 um. The layout follows Zeiss's description of the format (ZISRAW), with only the parts that a reader needs.
"""
import struct
import sys

CAMERA_PIXELS, STORED_PIXELS, CAMERA_PIXEL_UM = 32, 320, 0.1
RIGHT_UM = CAMERA_PIXEL_UM * CAMERA_PIXELS / STORED_PIXELS          # 0.01
FILE_ID = bytes(range(16))                                          # any 16 bytes

METADATA = f"""<ImageDocument><Metadata>
<Information><Image><SizeX>{CAMERA_PIXELS}</SizeX><SizeY>{CAMERA_PIXELS}</SizeY><SizeC>1</SizeC><PixelType>Gray16</PixelType>
<ComponentBitCount>16</ComponentBitCount><AcquisitionDateAndTime>2026-01-31T12:00:00Z</AcquisitionDateAndTime>
<Dimensions><Channels><Channel Id="Channel:0" Name="A"><PixelType>Gray16</PixelType></Channel></Channels></Dimensions>
</Image></Information>
<Scaling><Items><Distance Id="X"><Value>{CAMERA_PIXEL_UM}E-06</Value></Distance>
<Distance Id="Y"><Value>{CAMERA_PIXEL_UM}E-06</Value></Distance></Items></Scaling>
<CustomAttributes><LsmTag Name="PalmVersion">1</LsmTag></CustomAttributes>
</Metadata></ImageDocument>"""


def segment(name, data, room=0):
    """A part of the file: its name, the room it takes (a multiple of 32 bytes), the bytes that are used, and the data."""
    room = room or -(-len(data) // 32) * 32
    return struct.pack("<16sqq", name, room, len(data)) + data.ljust(room, b"\0")


def directory_entry(position):
    """Where the one block of pixels lies, how many camera pixels it covers, and with how many pixels it is stored."""
    sides = [(b"X", 0, CAMERA_PIXELS, 0.0, STORED_PIXELS), (b"Y", 0, CAMERA_PIXELS, 0.0, STORED_PIXELS), (b"C", 0, 1, 0.0, 1)]
    return (struct.pack("<2siqii6si", b"DV", 1, position, 0, 0, b"\0" * 6, len(sides))
            + b"".join(struct.pack("<4siifi", *side) for side in sides))


def write(path, slope=7, camera_pixel_um=CAMERA_PIXEL_UM):
    """`slope`: another number makes another image, which ImProc does not take for a copy of the first. `camera_pixel_um`: another pixel
    size for the same pixels."""
    xml = METADATA.replace(f"<Value>{CAMERA_PIXEL_UM}E-06<", f"<Value>{camera_pixel_um}E-06<").encode()
    pixels = b"".join(struct.pack("<H", (x * y + slope * x) % 60000) for y in range(STORED_PIXELS) for x in range(STORED_PIXELS))
    block_at = 32 + 512                                             # behind the first segment
    entry = directory_entry(block_at)
    block = segment(b"ZISRAWSUBBLOCK", (struct.pack("<iiq", 0, 0, len(pixels)) + entry).ljust(256, b"\0") + pixels)
    directory_at = block_at + len(block)
    directory = segment(b"ZISRAWDIRECTORY", struct.pack("<i", 1) + b"\0" * 124 + entry)
    metadata_at = directory_at + len(directory)
    metadata = segment(b"ZISRAWMETADATA", struct.pack("<ii", len(xml), 0) + b"\0" * 248 + xml)
    first = segment(b"ZISRAWFILE", struct.pack("<iiii16s16siqqiq", 1, 0, 0, 0, FILE_ID, FILE_ID, 0, directory_at, metadata_at,
                                               0, 0), room=512)
    with open(path, "wb") as fh:
        fh.write(first + block + directory + metadata)


def write_with_lost_bytes(path):
    """A file that lost 16 bytes in the middle of its pixels. All its tables stand before the pixels and one attachment behind them, so
    that only the place of the attachment shows the loss. ImProc 1.4.2 refuses it; earlier versions make an image with shifted pixels."""
    xml = METADATA.encode()
    pixels = b"".join(struct.pack("<H", (x * y + 3 * x) % 60000) for y in range(STORED_PIXELS) for x in range(STORED_PIXELS))
    metadata = segment(b"ZISRAWMETADATA", struct.pack("<ii", len(xml), 0) + b"\0" * 248 + xml)
    metadata_at = 32 + 512
    directory_at = metadata_at + len(metadata)
    attachments_at = directory_at + len(segment(b"ZISRAWDIRECTORY", b"\0" * 128 + directory_entry(0)))
    block_at = attachments_at + 32 + 256 + 128
    entry = directory_entry(block_at)
    directory = segment(b"ZISRAWDIRECTORY", struct.pack("<i", 1) + b"\0" * 124 + entry)
    block = segment(b"ZISRAWSUBBLOCK", (struct.pack("<iiq", 0, 0, len(pixels)) + entry).ljust(256, b"\0") + pixels)
    attachments = segment(b"ZISRAWATTDIR", struct.pack("<i", 1).ljust(256, b"\0")
                          + (b"A1" + b"\0" * 10 + struct.pack("<qi", block_at + len(block), 0)).ljust(128, b"\0"))
    first = segment(b"ZISRAWFILE", struct.pack("<iiii16s16siqqiq", 1, 0, 0, 0, FILE_ID, FILE_ID, 0, directory_at, metadata_at,
                                               0, attachments_at), room=512)
    block = block[:-len(pixels) // 2] + block[-len(pixels) // 2 + 16:]
    with open(path, "wb") as fh:
        fh.write(first + metadata + directory + attachments + block
                 + segment(b"ZISRAWATTACH", struct.pack("<i", 64).ljust(256, b"\0") + b"x" * 64))


if __name__ == "__main__":
    write(sys.argv[1])
