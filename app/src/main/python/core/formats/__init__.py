"""core.formats - UE4 file formats ke parsers/writers (texture, mesh, static mesh, material, props, model GLB, anim).
Pure library code: UI, settings file, ya root scripts import nahi karte. (Pehle ye root pe ue4*.py files thi.)"""
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # project root (dev me tool binaries yahan)


def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def write_bytes(path, data):
    with open(path, "wb") as fh:
        fh.write(data)
