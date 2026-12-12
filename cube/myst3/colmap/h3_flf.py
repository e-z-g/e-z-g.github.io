#!/usr/bin/env python3
r"""
A walk between two pictures made by MiniMax H3 (first and last frame to video
with audio) through a running ComfyUI.

    python h3_flf.py FIRST.png LAST.png OUT_DIR [--size 1280x768] [--frames 124] [--steps 8]
        [--turbo h3\minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors] [--turbo-strength 1]
        [--seed 1 | --seeds 1 2 3 4] [--prompt ...] [--server $COMFY_SERVER] [--comfy-output C:\ComfyUI\output]

As ComfyUI's MiniMax H3 image-to-video template: the pruned int8 fl2va model,
the Qwen3-VL text encoder (type minimax), MiniMaxH3ImageToVideo with both
frames, BasicGuider, res_multistep on the simple schedule, the 8-step turbo
LoRA at 8 steps (--turbo-strength 0 and --steps 20 for the model alone).
With --control, the model goes through H3's Fun ControlNet-Union patch with a
control video (depth, edges or pose) guiding the motion.
Width and height are multiples of 32; frames are 17k+5 (124 is 5.2 s at 24
fps). Writes OUT_DIR/walk.mp4 (24 fps, with H3's sound); with --seeds, one
walk_s<seed>.mp4 for each (H.264, with the sound), and every frame losslessly as
OUT_DIR/frames_s<seed>/0000.png ... (the master to measure and build from), all queued at once on the one server, so the models
load once. Standard library only.
"""
import argparse
import json
import os
import shutil
import time
import urllib.request
import uuid


def api(server, path, data=None):
    req = urllib.request.Request(server + path, data=json.dumps(data).encode() if data is not None else None,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('first'); ap.add_argument('last'); ap.add_argument('out')
    ap.add_argument('--size', default='1280x768'); ap.add_argument('--frames', type=int, default=124)
    ap.add_argument('--steps', type=int, default=8); ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--seeds', type=int, nargs='+', help='several walks, one for each seed, queued together')
    ap.add_argument('--turbo', default='h3\\minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors')
    ap.add_argument('--turbo-strength', type=float, default=1.0)
    ap.add_argument('--lora', nargs=2, action='append', default=[], metavar=('NAME', 'STRENGTH'),
                    help='another LoRA on the model after the turbo one (models/loras), e.g. h3\\h3-360-equirect-lora-v1.safetensors 0.75; repeat for more')
    ap.add_argument('--unet', default='minimax_h3_fl2va_pruned_int8_convrot.safetensors',
                    help='the H3 model file (minimax_h3_fl2va_pruned_w6a8.safetensors is the smaller, 16 GB)')
    ap.add_argument('--control', help="a control video (depth_walk.py's depth, near white) for H3's Fun ControlNet-Union")
    ap.add_argument('--control-strength', type=float, default=1.0)
    ap.add_argument('--control-end', type=float, default=1.0, help='the share of the steps the control guides')
    ap.add_argument('--init', help='a video to start from (a rendered walk), sampled at --denoise: the low-denoise pass '
                    '(needs the MiniMaxH3VideoInitLatent node, pc_scripts/comfy_nodes/minimax_h3_init.py, in custom_nodes)')
    ap.add_argument('--denoise', type=float, default=1.0)
    ap.add_argument('--guide', nargs=2, action='append', default=[], metavar=('PNG', 'FRAME'),
                    help='a picture the walk passes through at FRAME (MiniMaxH3AddGuide); repeat for more')
    ap.add_argument('--inpaint-source', help='a video whose pixels outside --inpaint-mask are kept: H3 Fun ControlNet-Union inpainting '
                    '(the movie walks, 11 December 2026: the game\'s movie as a fixed centre, the walk drawn round it)')
    ap.add_argument('--inpaint-mask', help='a video, white where the walk is drawn, black where --inpaint-source shows')
    ap.add_argument('--keep', nargs=2, metavar=('VIDEO', 'MASK_VIDEO'), help='VIDEO held fixed where MASK_VIDEO is black, at every step '
                    '(a latent noise mask, MiniMaxH3KeepLatent in pc_scripts/comfy_nodes/minimax_h3_init.py); the model draws the white')
    ap.add_argument('--keep-shrink', type=int, default=1)
    ap.add_argument('--no-last', action='store_true', help='LAST not given to H3 as the end frame (still copied; for --keep: the kept video '
                    'carries the end, and an end frame pulled the rest there early, 12 December 2026)')
    ap.add_argument('--control-patch', default='minimax_h3_fun_controlnet_union_pruned_int8_convrot.safetensors')
    ap.add_argument('--prompt', default='A smooth, steady first-person camera walking slowly forward along the pier, the same place '
                    'throughout, the scene getting nearer, no cuts, static lighting. Audio: soft footsteps on wood, gentle waves.')
    ap.add_argument('--server', default=os.environ.get('COMFY_SERVER', 'http://127.0.0.1:8189'))
    ap.add_argument('--comfy-input', default=r'C:\ComfyUI\input'); ap.add_argument('--comfy-output', default=r'C:\ComfyUI\output')
    ap.add_argument('--timeout', type=int, default=5400)
    ap.add_argument('--upscale', nargs='+', help="WxH: the sampled latent doubled (or to any size) by H3's trained latent upscaler "
                    "(core ComfyUI's MiniMaxH3LatentUpscaleWithModel) before decoding")
    ap.add_argument('--upscale-model', default='minimax_h3_latent_upscaler_3d_conv_v1_bf16.safetensors')
    ap.add_argument('--pass2-denoise', type=float, nargs='+', help='after --upscale, a second pass at the new size from the upscaled '
                    'latent at this denoise (the first frames conditioned at the new size)')
    ap.add_argument('--pass2-steps', type=int, default=4)
    ap.add_argument('--decode-vae', help='decode with this VAE file instead (MiniMax-H3-X2-Detail-v1.safetensors: twice the size, '
                                         'through the ComfyUI-MiniMaxH3_LatentUpscaler add-on\'s MiniMaxH3VAEDecodeFast)')
    a = ap.parse_args()
    W, H = (int(x) for x in a.size.split('x'))
    names = []
    if a.control:
        shutil.copy(a.control, os.path.join(a.comfy_input, 'h3_control.mp4'))
    if a.init:
        shutil.copy(a.init, os.path.join(a.comfy_input, 'h3_init.mp4'))
    if a.keep:
        shutil.copy(a.keep[0], os.path.join(a.comfy_input, 'h3_keep.mp4')); shutil.copy(a.keep[1], os.path.join(a.comfy_input, 'h3_keep_mask.mp4'))
    if a.inpaint_source:
        shutil.copy(a.inpaint_source, os.path.join(a.comfy_input, 'h3_inpaint_source.mp4'))
        shutil.copy(a.inpaint_mask, os.path.join(a.comfy_input, 'h3_inpaint_mask.mp4'))
    for f, n in ((a.first, 'h3_first.png'), (a.last, 'h3_last.png')):
        shutil.copy(f, os.path.join(a.comfy_input, n)); names.append(n)
    for k, (f, _) in enumerate(a.guide):
        shutil.copy(f, os.path.join(a.comfy_input, f'h3_guide{k}.png'))
    seeds = a.seeds or [a.seed]
    queued = []
    for seed in seeds:
      g = {
          '1': {'class_type': 'UNETLoader', 'inputs': {'unet_name': a.unet, 'weight_dtype': 'default'}},
          '2': {'class_type': 'LoraLoaderModelOnly', 'inputs': {'model': ['1', 0], 'lora_name': a.turbo, 'strength_model': a.turbo_strength}},
          '3': {'class_type': 'CLIPLoader', 'inputs': {'clip_name': 'qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors', 'type': 'minimax'}},
          '4': {'class_type': 'VAELoader', 'inputs': {'vae_name': 'minimax_h3_video_vae_fp16.safetensors'}},
          '5': {'class_type': 'VAELoader', 'inputs': {'vae_name': 'minimax_h3_audio_vae_fp32.safetensors'}},
          '6': {'class_type': 'LoadImage', 'inputs': {'image': names[0]}},
          '7': {'class_type': 'LoadImage', 'inputs': {'image': names[1]}},
          '8': {'class_type': 'MiniMaxH3ImageToVideo', 'inputs': {'clip': ['3', 0], 'vae': ['4', 0], 'prompt': a.prompt, 'width': W, 'height': H,
                                                                  'length': a.frames, 'first_frame': ['6', 0], 'last_frame': ['7', 0]}},
          '9': {'class_type': 'BasicGuider', 'inputs': {'model': ['2', 0], 'conditioning': ['8', 0]}},
          '10': {'class_type': 'RandomNoise', 'inputs': {'noise_seed': seed}},
          '11': {'class_type': 'KSamplerSelect', 'inputs': {'sampler_name': 'res_multistep'}},
          '12': {'class_type': 'BasicScheduler', 'inputs': {'model': ['2', 0], 'scheduler': 'simple', 'steps': a.steps, 'denoise': 1.0}},
          '13': {'class_type': 'SamplerCustomAdvanced', 'inputs': {'noise': ['10', 0], 'guider': ['9', 0], 'sampler': ['11', 0],
                                                                   'sigmas': ['12', 0], 'latent_image': ['8', 1]}},
          '14': {'class_type': 'VAEDecode', 'inputs': {'samples': ['13', 0], 'vae': ['4', 0]}},
          '15': {'class_type': 'VAEDecodeAudio', 'inputs': {'samples': ['13', 0], 'vae': ['5', 0]}},
          '16': {'class_type': 'CreateVideo', 'inputs': {'images': ['14', 0], 'audio': ['15', 0], 'fps': 24.0}},
          '17': {'class_type': 'SaveVideo', 'inputs': {'video': ['16', 0], 'filename_prefix': 'video/h3_flf', 'format': 'auto', 'codec': 'auto'}},
          # every decoded frame as a PNG too: the lossless master (the MP4 is H.264, for a quick look and the sound)
          '18': {'class_type': 'SaveImage', 'inputs': {'images': ['14', 0], 'filename_prefix': f'h3_frames/{uuid.uuid4().hex[:8]}_s{seed}'}},
      }
      base = ['2', 0]
      if a.lora:
          # more LoRAs after the turbo one: every use of the turbo-LoRA'd model moved to the last of them
          prev = ['2', 0]
          for k, (name, st) in enumerate(a.lora):
              g[str(90 + k)] = {'class_type': 'LoraLoaderModelOnly', 'inputs': {'model': prev, 'lora_name': name, 'strength_model': float(st)}}
              prev = [str(90 + k), 0]
          for key in ('9', '12'):
              g[key]['inputs']['model'] = prev
          base = prev
      cond = ['8', 0]
      for k, (_, fr) in enumerate(a.guide):
          g[str(80 + 2 * k)] = {'class_type': 'LoadImage', 'inputs': {'image': f'h3_guide{k}.png'}}
          g[str(81 + 2 * k)] = {'class_type': 'MiniMaxH3AddGuide', 'inputs': {'positive': cond, 'vae': ['4', 0], 'latent': ['8', 1],
                                                                            'image': [str(80 + 2 * k), 0], 'frame_idx': int(fr)}}
          cond = [str(81 + 2 * k), 0]
      g['9']['inputs']['conditioning'] = cond
      if a.control or a.inpaint_source:
          # the turbo-LoRA'd model through the ControlNet patch, guided by the control video's frames and/or inpainting
          g['30'] = {'class_type': 'ModelPatchLoader', 'inputs': {'name': a.control_patch}}
          g['33'] = {'class_type': 'MiniMaxH3FunControlNetApply', 'inputs': {'model': g['9']['inputs']['model'], 'model_patch': ['30', 0], 'vae': ['4', 0],
                                                                             'strength': a.control_strength, 'start_percent': 0.0,
                                                                             'end_percent': a.control_end}}
          if a.control:
              g['31'] = {'class_type': 'LoadVideo', 'inputs': {'file': 'h3_control.mp4'}}
              g['32'] = {'class_type': 'GetVideoComponents', 'inputs': {'video': ['31', 0]}}
              g['33']['inputs']['control_video'] = ['32', 0]
          if a.inpaint_source:
              g['34'] = {'class_type': 'LoadVideo', 'inputs': {'file': 'h3_inpaint_source.mp4'}}
              g['35'] = {'class_type': 'GetVideoComponents', 'inputs': {'video': ['34', 0]}}
              g['36'] = {'class_type': 'LoadVideo', 'inputs': {'file': 'h3_inpaint_mask.mp4'}}
              g['37'] = {'class_type': 'GetVideoComponents', 'inputs': {'video': ['36', 0]}}
              g['38'] = {'class_type': 'ImageToMask', 'inputs': {'image': ['37', 0], 'channel': 'red'}}
              g['33']['inputs'].update(source_video=['35', 0], mask=['38', 0])
          g['9']['inputs']['model'] = ['33', 0]
          g['12']['inputs']['model'] = ['33', 0]
      if a.init:
          # the rendered walk's frames as the starting latent, noised to --denoise and sampled from there
          g['40'] = {'class_type': 'LoadVideo', 'inputs': {'file': 'h3_init.mp4'}}
          g['41'] = {'class_type': 'GetVideoComponents', 'inputs': {'video': ['40', 0]}}
          g['42'] = {'class_type': 'MiniMaxH3VideoInitLatent', 'inputs': {'latent': ['8', 1], 'vae': ['4', 0], 'images': ['41', 0]}}
          g['13']['inputs']['latent_image'] = ['42', 0]
          g['12']['inputs']['denoise'] = a.denoise
      if a.keep:
          # the kept video's latent as the starting latent, its noise mask holding the kept cells at every step
          g['44'] = {'class_type': 'LoadVideo', 'inputs': {'file': 'h3_keep.mp4'}}
          g['45'] = {'class_type': 'GetVideoComponents', 'inputs': {'video': ['44', 0]}}
          g['46'] = {'class_type': 'LoadVideo', 'inputs': {'file': 'h3_keep_mask.mp4'}}
          g['47'] = {'class_type': 'GetVideoComponents', 'inputs': {'video': ['46', 0]}}
          g['48'] = {'class_type': 'MiniMaxH3KeepLatent', 'inputs': {'latent': ['8', 1], 'vae': ['4', 0], 'images': ['45', 0], 'mask_images': ['47', 0],
                                                                    'shrink': a.keep_shrink, 'keep_first': True}}
          g['13']['inputs']['latent_image'] = ['48', 0]
          g['12']['inputs']['denoise'] = a.denoise          # below 1: the rest starts from the kept video's own frames, noised
      if a.no_last:
          g['8']['inputs'].pop('last_frame', None)
      if a.upscale:
          # one or more upscales, each (with --pass2-denoise, one value per upscale or one for all) followed by a pass
          g['50'] = {'class_type': 'LatentUpscaleModelLoader', 'inputs': {'model_name': a.upscale_model}}
          last = ['13', 0]
          for u, size in enumerate(a.upscale):
              UW, UH = (int(v) for v in size.split('x'))
              b = 60 + 10 * u
              g[str(b)] = {'class_type': 'MiniMaxH3LatentUpscaleWithModel', 'inputs': {'model': ['50', 0], 'samples': last, 'width': UW, 'height': UH}}
              last = [str(b), 0]
              if a.pass2_denoise:
                  d = a.pass2_denoise[min(u, len(a.pass2_denoise) - 1)]
                  g[str(b + 1)] = dict(g['8']); g[str(b + 1)]['inputs'] = dict(g['8']['inputs'], width=UW, height=UH)
                  g[str(b + 2)] = {'class_type': 'BasicGuider', 'inputs': {'model': base, 'conditioning': [str(b + 1), 0]}}
                  g[str(b + 3)] = {'class_type': 'BasicScheduler', 'inputs': {'model': base, 'scheduler': 'simple', 'steps': a.pass2_steps, 'denoise': d}}
                  g[str(b + 4)] = {'class_type': 'SamplerCustomAdvanced', 'inputs': {'noise': ['10', 0], 'guider': [str(b + 2), 0], 'sampler': ['11', 0],
                                                                                   'sigmas': [str(b + 3), 0], 'latent_image': last}}
                  last = [str(b + 4), 0]
          g['14']['inputs']['samples'] = last; g['15']['inputs']['samples'] = last
      if a.decode_vae:
          info = api(a.server, '/object_info/MiniMaxH3VAEDecodeFast')['MiniMaxH3VAEDecodeFast']['input']['required']
          inp = {k: v[1]['default'] for k, v in info.items() if len(v) > 1 and isinstance(v[1], dict) and 'default' in v[1]}
          if isinstance(info.get('output_device', [None])[0], list):
              inp['output_device'] = 'cpu' if 'cpu' in info['output_device'][0] else info['output_device'][0][0]
          g['19'] = {'class_type': 'VAELoader', 'inputs': {'vae_name': a.decode_vae}}
          inp.update({'samples': g['14']['inputs']['samples'], 'vae': ['19', 0]})
          g['14'] = {'class_type': 'MiniMaxH3VAEDecodeFast', 'inputs': inp}
      r = api(a.server, '/prompt', {'prompt': g, 'client_id': uuid.uuid4().hex})
      if r.get('node_errors'):
          raise SystemExit('node errors: ' + json.dumps(r['node_errors'])[:3000])
      queued.append((seed, r['prompt_id']))
    os.makedirs(a.out, exist_ok=True)
    t0 = time.time()
    for seed, pid in queued:
      while True:
        if time.time() - t0 > a.timeout * len(queued):
            api(a.server, '/interrupt', {})
            raise SystemExit(f'timed out after {time.time() - t0:.0f} s')
        h = api(a.server, f'/history/{pid}')
        if pid in h:
          st = h[pid].get('status', {})
          if st.get('status_str') == 'error':
              raise SystemExit('ComfyUI error: ' + json.dumps(st.get('messages', []))[-3000:])
          if st.get('completed'):
              break
        time.sleep(10)
      name = 'walk.mp4' if not a.seeds else f'walk_s{seed}.mp4'
      for key, items in h[pid]['outputs'].get('17', {}).items():
          for it in items if isinstance(items, list) else []:
              if isinstance(it, dict) and 'filename' in it:
                  shutil.copy(os.path.join(a.comfy_output, it.get('subfolder', ''), it['filename']), os.path.join(a.out, name))
      fdir = os.path.join(a.out, f'frames_s{seed}')
      os.makedirs(fdir, exist_ok=True)
      pngs = [it for it in h[pid]['outputs'].get('18', {}).get('images', []) if isinstance(it, dict) and 'filename' in it]
      for k, it in enumerate(pngs):
          shutil.move(os.path.join(a.comfy_output, it.get('subfolder', ''), it['filename']), os.path.join(fdir, f'{k:04d}.png'))
      print(f'{a.out}\\{name}: {W}x{H}, {a.frames} frames, {a.steps} steps, seed {seed}, {time.time() - t0:.0f} s since queued', flush=True)


if __name__ == '__main__':
    main()
