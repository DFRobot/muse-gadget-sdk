"""Wire-format and source-contract regression checks, not a runtime race test."""
import base64, json, re
from pathlib import Path
root = Path(__file__).resolve().parents[1]
s = (root/'components/muse/camera/k10_photo_upload.c').read_text(encoding="utf-8")
def literal(name):
    line = next(x for x in s.splitlines() if 'char '+name+'[]' in x)
    return json.loads(line.split('=',1)[1].strip().removesuffix(';'))
head, tail = literal('image_head'), literal('tail')
photo = (root/'tests/face_vectors/synthetic_480.jpg').read_bytes()
b64 = base64.b64encode(photo).decode()
prefix = json.dumps(dict(node_id='test-node', message='Requested photo',output_modality='text'))[:-1]
wire = prefix+head+b64+tail
parts = [wire[i:i+2048] for i in range(0,len(wire),2048)]
obj = json.loads(''.join(parts))
assert base64.b64decode(obj['items'][0]['data_base64'],validate=True)==photo
assert obj['items'][0]['mime_type']=='image/jpeg'
assert photo[:2]==b'\xff\xd8' and photo[-2:]==b'\xff\xd9'
assert max(map(len,parts))<=2048
assert 's_status == 200 && !s_overflow' in s
assert 'strlen(id) < 80' in s and 'id && id[0]' in s
assert s.index('++s_generation;',s.index('int status = s_status;')) < s.index('muse_link_req_cancel(stream)')
assert '(void *)(uintptr_t)generation' in s
assert 'no automatic retry' in s
assert 'permitted(authorized, deadline)' in s
camera = (root/'components/muse/camera/k10_camera.c').read_text(encoding="utf-8")
assert 'photo_upload_unconfirmed' in camera and 'chat-image' in camera
assert 'return camera_command(output_ok, show, false)' in camera
console=(root/'main/sdk_token_console.c').read_text(encoding="utf-8")
assert 'k10_camera_local_command(console_camera_output_ok' in console
transport=(root/'main/noise_control.cpp').read_text(encoding="utf-8")
a=transport.index('static bool req_pump_tx')
b=transport.index('req_op op;',a)
gate=transport[a:b]
assert 'xQueuePeek' in gate and 'next.len <= NOISE_TX_DMA_SMALL_CHUNK_BYTES' in gate
assert 'noise_tx_has_dma_headroom_reclaiming' in gate and 'noise_tx_has_contiguous_dma_headroom' in gate
assert 'REQ_LOW_RAM' in gate and 'REQ_TLS_BLOCK' in gate
print('PASS: JPEG wire reconstruction, chunk bound, ack/late-generation source guards, local-only console, large-op budget retained')
print('NOTE: callback races, remote API acceptance and actual image delivery require runtime/device tests')
