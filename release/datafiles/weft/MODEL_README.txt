Weft v6.2 ONNX staging bundle (--no-dino path)
==============================================

Model: model/v6_2_best_model_nodino.onnx  (copy installed at /opt/weft/v6_2_best_model_nodino.onnx on SteamBox)
ONNX SHA-256: 30ca5728bb514eaeeda070d9c00bc2c8a49bb1ebc57c80d0bc320aa1be90183f
Source checkpoint: /opt/weft/v6_2_best_model.pt (sha256 30dc74771c8614b974840fc250d2457400a2e7f50b4df3f0236eb9ab59aa452b), version v6.2, epoch 24
Opset: ai.onnx 18; single-file ONNX (weights embedded). torch 2.14.1+cu130 legacy TorchScript ONNX exporter (dynamo=False), opset 18; onnx 1.24.0; verified with onnxruntime 1.32.0 CPUExecutionProvider

INPUTS (one mesh per run; no batch axis)
  scalar_feats    float32 ['num_faces', 11]      RAW per-face scalar features from mesh_features.compute_triangle_features(...)['scalar_feats']. Do NOT normalize: (x - s_mean)/s_std clamped to [-10, 10] is baked into the ONNX graph.
  rosy_feats      float32 ['num_faces', 3, 2]    feats['rosy_feats']: [:,0]=z_curv_raw, [:,1]=z_curv_smooth, [:,2]=z_rim, each as (real, imag) of a 4-RoSy complex in the face frame (e1,e2).
  edge_index      int64   [2, 'num_edges']       feats['edge_index'] cast to int64. Row 0 = src face, row 1 = dst face. Directed dual edges across interior manifold edges (both directions present). Face indices in [0, num_faces).
  edge_transport  float32 ['num_edges', 2]       feats['edge_transport'] = (cos 4*kappa_ij, sin 4*kappa_ij), parallel transport src->dst.
  edge_scalar     float32 ['num_edges', 4]       feats['edge_scalar'] = [dihedral, |dihedral|, log(edge_len/mean_edge_len), (|dihedral| > 30 deg)].
  edge_dir_dst    float32 ['num_edges', 2]       feats['edge_dir_dst'] = (cos 4*phi_i, sin 4*phi_i), shared-edge direction in dst face frame, 4-RoSy lifted.
  sem_feats       float32 ['num_faces', 48]      Projected DINOv2 semantic features (48-d PCA). For --no-dino pass ALL ZEROS. Must have shape (num_faces, 48), not (1, 48).
  has_sem         float32 ['num_faces', 1]       Semantic modality indicator bit. For --no-dino pass ALL ZEROS (shape (num_faces,1)). With semantics pass all ones.

OUTPUTS
  z_pred          float32 ['num_faces', 2]       Unit 4-RoSy complex (real, imag) in each face's (e1, e2) frame. theta = atan2(z[:,1], z[:,0]) / 4; direction_u = cos(theta)*e1 + sin(theta)*e2, normalized.
  confidence      float32 ['num_faces']          Per-face field confidence in [0,1] (sigmoid head).
  log_size        float32 ['num_faces']          Raw sizing head = pred log_density_scale (checkpoint sizing_target='log_density_scale'; positive = denser). Not yet centered/exponentiated.

PREPROCESSING (before calling the ONNX session)
  1. Load OBJ with mesh_features.parse_obj_polygons(path) -> V, Q, T. If quads exist, split each quad into triangles (Q[:,[0,1,2]] and Q[:,[0,2,3]]) and append to T (as weft_v6_2_predict.py does).
  2. feats = mesh_features.compute_triangle_features(V, T, smooth_iters=5). It normalizes vertices internally (center bbox, divide by max bbox extent).
  3. Feed feats['scalar_feats'] RAW float32 (normalization baked in), feats['rosy_feats'], feats['edge_index'].astype(int64), feats['edge_transport'], feats['edge_scalar'], feats['edge_dir_dst'].
  4. --no-dino: sem_feats = zeros((F,48), float32), has_sem = zeros((F,1), float32).
  5. All float inputs must be float32 and C-contiguous.
  Baked into the graph: scalar_feats = clamp((scalar_feats - s_mean) / s_std, -10, 10)
    s_mean = [-0.819959, 0.470087, 0.335983, 0.632545, 0.145503, 0.033966, 0.146499, 0.904185, 0.995389, 0.265814, 0.614282]
    s_std  = [1.464884, 0.239023, 0.404615, 0.684656, 0.356235, 0.181141, 0.170658, 0.410769, 1.542678, 0.82893, 0.599859]
    scalar feature order: log_area, aspect, mean_abs_dih, max_abs_dih, mean_signed_dih, on_rim, certainty_norm, anisotropy, log_lam1, log_lam2, curv_agree

POSTPROCESSING (--no-dino, same as neo_scripts/weft_v6_2_predict.py)
  z_pred -> theta = atan2(z[:,1], z[:,0]) / 4; u = cos(theta)[:,None]*feats['e1'] + sin(theta)[:,None]*feats['e2']; u /= max(||u||, 1e-12).
  Optional partial-symmetry coupling (compute_partial_symmetry_v62 in neo_scripts/weft_v6_2_predict.py, on unless --no-partial-sym) couples u and pred_log_ds across L/R twins; with --no-dino its semantic gate is 1.
  pred_log_ds = log_size (sizing_target == 'log_density_scale'); plus prototype prior only when DINO is on (0 for --no-dino).
  pred_centered = (pred_log_ds - median(pred_log_ds)).astype(float32); density_scale = clip(exp(ds_gain * pred_centered), ds_lo=0.4, ds_hi=5.0) (defaults ds_gain=1.0).

EXPORT NOTE
  The TorchScript exporter lowered torch index_add_ (scatter-add over destination faces, used for degree counting and message aggregation) to ScatterElements WITHOUT reduction, which overwrites duplicate indices instead of summing them; real meshes have duplicate dst faces, so the raw export was wrong (max abs err ~2.0 on z_pred). All 21 ScatterElements nodes were patched to reduction='add'. The patched model is the one shipped and verified.

PARITY: PyTorch v6_2_best_model.pt (CPU, --no-dino reference call: normalized scalar feats, sem_feats=None, has_sem=0.0) vs ONNX Runtime
  Criteria: max_abs_err < 1e-4 and cosine_sim > 0.99999. Result: PASSED
  Overall max abs err 5.251e-05, min cosine sim 0.999999999999

  case                                                                F       E |     z max    z mean |  conf max |   log max |  dens max | min cos
  synthetic_nodino_F512_E1400                                       512    1400 |  3.67e-06  2.49e-07 |  3.58e-07 |  7.15e-07 |  9.54e-07 | 1.0000000000
  synthetic_nodino_F37_E90                                           37      90 |  3.22e-06  3.38e-07 |  1.79e-07 |  4.17e-07 |  9.54e-07 | 1.0000000000
  synthetic_nodino_F5000_E15000                                    5000   15000 |  2.71e-05  3.12e-07 |  5.96e-07 |  1.16e-06 |  1.91e-06 | 1.0000000000
  synthetic_with_sem_F512_E1400 (sem path, not --no-dino)           512    1400 |  1.28e-05  2.96e-07 |  2.98e-07 |  1.01e-06 |  1.67e-06 | 1.0000000000
  mesh:/home/micron/work/weft_v4/welded_open/open_poly_tea_set_01_5d2f9e__tea_set_01_teapot_01.obj   8432   25296 |  3.07e-06  5.08e-08 |  2.38e-07 |  7.75e-07 |  1.43e-06 | 1.0000000000
  mesh:/home/micron/work/lcqremesh_poc/data/raw_export2/Ant__48271a2a.obj  17384   52152 |  7.14e-06  5.54e-08 |  2.98e-07 |  1.07e-06 |  2.15e-06 | 1.0000000000
  mesh:/home/micron/work/weft_v3/retri/pirate_tpose__324cf6d1.obj  11000   31820 |  1.69e-05  1.15e-07 |  5.36e-07 |  5.96e-07 |  1.67e-06 | 1.0000000000
  mesh:/home/micron/work/weft_v6_2/eval/aslan_v62_autocenter/aslan_proxy_65k_preprocessed.obj  64725  194136 |  5.25e-05  1.07e-07 |  9.54e-07 |  5.96e-07 |  1.91e-06 | 1.0000000000
  (dens = post-processed density_scale = clip(exp(log_size - median(log_size)), 0.4, 5.0))

  End-to-end vs the saved output of weft_v6_2_predict.py --no-dino --no-partial-sym:
    open_poly_tea_set_01_5d2f9e__tea_set_01_teapot_01.obj: density_scale max 1.43e-06 cos 1.0000000000, pred_log_ds max 6.85e-07 cos 1.0000000000, confidence max 2.38e-07 cos 1.0000000000
    pirate_tpose__324cf6d1.obj: density_scale max 1.67e-06 cos 1.0000000000, pred_log_ds max 5.81e-07 cos 1.0000000000, confidence max 5.36e-07 cos 1.0000000000

BUNDLE CONTENTS
  model/         ONNX model, MODEL_SPEC.json (machine-readable spec), this README.txt
  weft_src/      /opt/weft sources: model.py, mesh_features.py, semantic_features.py, partial_symmetry.py, quad_cleanup.py, planar_simplify.py, weft_predict.py; fast_raster.cpp (C++ source of fast_raster.so) + fast_raster_BUILD.txt
  neo_scripts/   weft_v6_2_predict.py, weft_v6_2_remesh.py (from /home/micron/src/_neo/scripts)
  lcqremesh/     lcqremesh_diff_from_25f2a9a.patch, lcqremesh_upstream.txt, sharp_edges.py (untracked), plus lcqremesh_libQEx_submodule_diff.patch (submodule change not shown by git diff 25f2a9a)
  verification/  export_weft_v62_onnx.py, verify_weft_v62_onnx.py, parity_results.json, parity_vs_predict_script.json

NOTES
  - semantic_features.py is only needed for the DINO path (it loads fast_raster.so and DINOv2 via transformers); --no-dino does not use it.
  - The neo scripts hard-code sys.path /opt/weft and /opt/lcqremesh/repo; adjust paths when porting.
  - Minimal ONNX Runtime call:
      import onnxruntime as ort, numpy as np
      s = ort.InferenceSession('v6_2_best_model_nodino.onnx', providers=['CPUExecutionProvider'])
      z, conf, log_size = s.run(['z_pred','confidence','log_size'], {
          'scalar_feats': feats['scalar_feats'].astype(np.float32), 'rosy_feats': feats['rosy_feats'].astype(np.float32),
          'edge_index': feats['edge_index'].astype(np.int64), 'edge_transport': feats['edge_transport'].astype(np.float32),
          'edge_scalar': feats['edge_scalar'].astype(np.float32), 'edge_dir_dst': feats['edge_dir_dst'].astype(np.float32),
          'sem_feats': np.zeros((F,48), np.float32), 'has_sem': np.zeros((F,1), np.float32)})
