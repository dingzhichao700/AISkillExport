import json
import copy
import struct
import unittest
from unittest.mock import patch
import bridge_evidence as b
from contracts import capabilities_compatible

def leb(n):
    out=bytearray()
    while True:
        byte=n&127;n>>=7;out.append(byte|(128 if n else 0))
        if not n:return bytes(out)

def image(duplicate=False):
    memory=bytearray(512)
    for offset,value in [(32,b'xxuuuuu\0'),(48,b'i4uui4\0'),(80,b'System.Nullable`1<i8>\0'),(112,b's30\0'),(144,b'UnityEngine.Color\0'),(168,b's1\0')]:memory[offset:offset+len(value)]=value
    calls=struct.pack('<IIIIII',34,1,48,2,0,0);memory[256:280]=calls
    memory[320:344]=struct.pack('<IIIIII',80,112,144,168,0,0)
    if duplicate:memory[384:408]=calls
    def section(n,data):return bytes([n])+leb(len(data))+data
    # Split data in the middle of a table pair: reads use loaded linear memory.
    segments=[(0,memory[:332]),(332,memory[332:])]
    data=leb(len(segments))+b''.join(b'\0\x41'+leb(off)+b'\x0b'+leb(len(buf))+buf for off,buf in segments)
    elements=b'\x01\x00\x41\x01\x0b\x02\x05\x06'
    return b'\0asm\x01\0\0\0'+section(9,elements)+section(11,data)

class BridgeEvidenceTests(unittest.TestCase):
    def test_actual_registered_alias_and_suffix_string_are_candidates(self):
        p=b.registries(image(),{'5':'__M2N_compiler_alias','6':'__M2N_i4uui4'})
        self.assertEqual(p['m2n'],{'uuuuu','i4uui4'})
        self.assertEqual(p['types']['System.Nullable`1<i8>'],'s30')
        self.assertEqual((p['registryAddress'],p['typeRegistryAddress'],p['entries']),(256,320,2))

    def test_multiple_complete_tables_are_not_guessed(self):
        with self.assertRaisesRegex(ValueError,'not uniquely'):
            b.registries(image(True),{'5':'__M2N_alias','6':'__M2N_alias2'})

    def test_wrong_direction_cannot_prove_m2n(self):
        with self.assertRaises(ValueError):b.registries(image(),{'5':'__N2M_alias','6':'__N2M_alias2'})

    def test_no_authenticated_base_anchor_keeps_new_call_unproven(self):
        proof=b.from_record({'baseVersion':'nonexistent-fixture'},['required-bridge:new'])
        self.assertEqual(proof['status'],'unavailable')
        self.assertEqual(capabilities_compatible([],['required-bridge:new'],proof),(False,['required-bridge:new']))

    def test_missing_symbol_still_rejected_when_bridge_is_proved(self):
        required='required-bridge:instance:object(object,object,object)'
        p={'supported':[required],'rejected':[]}
        self.assertEqual(capabilities_compatible([], [required],p),(True,[]))
        self.assertEqual(capabilities_compatible([], [required,'missing:Wx:Method'],p),(False,['missing:Wx:Method']))

    def test_missing_actual_bridge_overrides_old_nominal_guess(self):
        required='required-bridge:instance:object(object,object,object)'
        self.assertEqual(capabilities_compatible([required],[required],{'supported':[],'rejected':[required]}),(False,[required]))

    def test_unknown_abi_callback_and_function_pointer_still_rejected(self):
        for required in ('required-bridge:unknown-layout','callback:New','pinvoke:New','native-function-pointer:New'):
            self.assertEqual(capabilities_compatible([], [required],{'supported':[],'rejected':[]}),(False,[required]))

class ScopedDelegateEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.key='required-bridge:instance:generic:!2(generic:!0,generic:!1)'
        self.identity={'baseVersion':'base','wasmSha256':'wasm','runtimeCommit':'commit','mscorlibSha256':'metadata'}
        self.call='generic-callsite:'+self.key+'\tHot\t06000001\t00000004\tclosed Invoke'
        self.construction='delegate-construction-site:closed\tLogin\t06000002\t00000008\tldftn hot static'
        self.certificate={'schema':1,'identity':self.identity,'assemblies':{'Hot.dll':'hot','Login.dll':'login'},
            'requirement':self.key,'closedDelegate':'closed','callsiteRows':[self.call],
            'constructionRows':[self.construction],'requiredM2n':['uuus19','uus19']}
        self.requirements=[self.key,self.call,self.construction];self.hashes={'Hot.dll':'hot','Login.dll':'login'};self.m2n={'uuus19','uus19'}

    def support(self,certificate=None,requirements=None,hashes=None,identity=None,m2n=None):
        return b.scoped_delegate_support(certificate or self.certificate,self.requirements if requirements is None else requirements,
            self.hashes if hashes is None else hashes,self.identity if identity is None else identity,self.m2n if m2n is None else m2n)

    def test_exact_audited_graph_and_identity_can_be_proved(self):
        self.assertEqual(self.support(),[self.key])

    def test_foreign_base_runtime_or_metadata_not_proved(self):
        for field in self.identity:
            identity=dict(self.identity);identity[field]='different'
            self.assertEqual(self.support(identity=identity),[])

    def test_changed_hot_target_assembly_not_proved(self):
        self.assertEqual(self.support(hashes={'Hot.dll':'hot','Login.dll':'changed'}),[])
        self.assertEqual(self.support(hashes={'Hot.dll':'hot','Login.dll':'login','Unreviewed.dll':'new'}),[])

    def test_extra_same_shape_generic_caller_not_blanket_proved(self):
        self.assertEqual(self.support(requirements=self.requirements+[self.call+'different closed target']),[])

    def test_new_constructor_or_native_target_origin_not_proved(self):
        self.assertEqual(self.support(requirements=self.requirements+[self.construction+' native target']),[])

    def test_missing_creation_or_callsite_not_proved(self):
        self.assertEqual(self.support(requirements=[self.key,self.call]),[])
        self.assertEqual(self.support(requirements=[self.key,self.construction]),[])

    def test_bridge_presence_alone_and_missing_actual_bridge_not_proved(self):
        self.assertEqual(self.support(requirements=[self.key]),[])
        self.assertEqual(self.support(m2n={'uuus19'}),[])

if __name__=='__main__':unittest.main()
