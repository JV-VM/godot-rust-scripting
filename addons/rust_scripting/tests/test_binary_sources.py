import random, struct, sys, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'rust'))
from binary_sources import sources, MAX_BYTES, Reader

CODE='// godot-rust-script\n// Unicode 🚀\npub struct Script;\n'
def binary(*,big=False,kind='RustScript',source=CODE,variant=5,identifier='',extra=b'',version=6):
    order='>' if big else '<'
    u32=lambda n:struct.pack(order+'I',n)
    u64=lambda n:struct.pack(order+'Q',n)
    string=lambda s:u32(len(s.encode())+1)+s.encode()+b'\0'
    header=b'RSRC'+struct.pack('<II',int(big),0)+u32(4)+u32(7)+u32(version)+string(kind)+u64(0)+u32(3)+u64(0)+b'\0'*44
    header+=u32(1)+string('rust_source_code')+u32(0)+u32(1)
    path='local://'+identifier if identifier else 'res://script.res'
    offset=len(header)+len(string(path))+8
    return header+string(path)+u64(offset)+string(kind)+u32(1)+u32(0)+u32(variant)+string(source)+extra+b'RSRC'

class BinarySources(unittest.TestCase):
    def test_utf8_endian_and_marker(self):
        for version in (3,4,5,6):
            for big in (False,True):self.assertEqual(sources(binary(big=big,version=version)),[('',CODE)])
        for version in (2,7):
            with self.assertRaisesRegex(ValueError,'formats'):sources(binary(version=version))
        self.assertEqual(sources(binary(kind='GDScript')),[])
        self.assertEqual(sources(binary(source='pub struct Core;')),[])
    def test_wrong_type_and_corrupt_lengths_fail_closed(self):
        with self.assertRaisesRegex(ValueError,'not a String'):sources(binary(variant=3))
        for data in (b'RSRC\0',b'RESC',b'RSCC'+b'\xff'*20,b'RSRC'+b'\xff'*100):
            with self.assertRaises(ValueError):sources(data)
        with self.assertRaises(ValueError):sources(b'RSCC'+struct.pack('<III',2,4096,MAX_BYTES+1)+b'\0'*8)
    def test_every_truncation_is_bounded(self):
        data=binary()
        for size in range(len(data)-4):
            with self.assertRaises(ValueError):sources(data[:size])
    def test_mutated_headers_do_not_raise_unbounded_work(self):
        rng=random.Random(493)
        for _ in range(400):
            data=bytearray(binary());point=rng.randrange(4,130)
            data[point:point+4]=rng.randbytes(4)
            try:sources(bytes(data))
            except ValueError:pass
    def test_variant_depth_and_count_budgets(self):
        r=Reader(struct.pack('<II',30,0x7fffffff))
        with self.assertRaises(ValueError):r.variant()
        r=Reader(struct.pack('<II',30,1)*70+struct.pack('<I',1))
        with self.assertRaisesRegex(ValueError,'nesting'):r.variant()
if __name__=='__main__':unittest.main()
