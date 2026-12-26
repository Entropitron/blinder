# SPDX-FileCopyrightText: 2011-2022 Blender Foundation
#
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations


def _configure_argument_parser():
    import argparse
    # No help because it conflicts with general Python scripts argument parsing
    parser = argparse.ArgumentParser(description="Cycles Addon argument parser",
                                     add_help=False)
    parser.add_argument("--cycles-print-stats",
                        help="Print rendering statistics to stderr",
                        action='store_true')
    parser.add_argument("--cycles-device",
                        help="Set the device to use for Cycles, overriding user preferences and the scene setting."
                             "Valid options are 'CPU', 'CUDA', 'OPTIX', or 'METAL'."
                             "Additionally, you can append '+CPU' to any GPU type for hybrid rendering.",
                        default=None)
    return parser


def _parse_command_line():
    import sys

    argv = sys.argv[1:]
    if not argv:
        return

    parser = _configure_argument_parser()
    # Accept --cycles-device and --cycles-print-stats both before and after "--",
    # with trailing arguments after "--" taking precedence for backward compatibility.
    if "--" in argv:
        sep = argv.index("--")
        pre_args, _ = parser.parse_known_args(argv[:sep])
        post_args, _ = parser.parse_known_args(argv[sep + 1:])
        print_stats = bool(pre_args.cycles_print_stats or post_args.cycles_print_stats)
        cycles_device = post_args.cycles_device or pre_args.cycles_device
    else:
        args, _ = parser.parse_known_args(argv)
        print_stats = bool(args.cycles_print_stats)
        cycles_device = args.cycles_device

    if print_stats:
        import _cycles
        _cycles.enable_print_stats()

    if cycles_device:
        import _cycles
        if not _cycles.set_device_override(cycles_device):
            sys.exit(1)
        _sync_cycles_cli_device(cycles_device)


def _sync_cycles_cli_device(device_spec: str) -> None:
    """Sync Cycles addon preferences and active scene device with ``--cycles-device``."""
    try:
        import blinder

        addon = blinder.context.preferences.addons.get("cycles")
        if addon is None:
            return
        cprefs = addon.preferences
        raw = str(device_spec).strip().upper()
        hybrid_cpu = raw.endswith("+CPU")
        backend = raw[:-4] if hybrid_cpu else raw
        scene = getattr(blinder.context, "scene", None)
        if backend in {"CPU", "NONE"}:
            cprefs.compute_device_type = "NONE"
            cprefs.get_devices()
            for dev in cprefs.devices:
                dev.use = dev.type == "CPU"
            if scene is not None and hasattr(scene, "cycles"):
                scene.cycles.device = "CPU"
            return
        cprefs.compute_device_type = backend
        cprefs.get_devices()
        matching = [d for d in cprefs.devices if d.type == backend]
        if matching:
            for dev in cprefs.devices:
                dev.use = (dev.type == backend) or (hybrid_cpu and dev.type == "CPU")
            if scene is not None and hasattr(scene, "cycles"):
                scene.cycles.device = "GPU"
    except Exception:
        pass


def init():
    import blinder
    import _cycles
    import os.path

    path = os.path.dirname(__file__)
    user_path = os.path.dirname(os.path.abspath(blinder.utils.user_resource('CONFIG', path='')))

    _cycles.init(path, user_path, blinder.app.background)
    _parse_command_line()


def exit():
    import _cycles
    _cycles.exit()


def create(engine, data, region=None, v3d=None, rv3d=None, preview_osl=False):
    import _cycles
    import blinder

    data = data.as_pointer()
    prefs = blinder.context.preferences.as_pointer()
    screen = 0
    if region:
        screen = region.id_data.as_pointer()
        region = region.as_pointer()
    if v3d:
        screen = screen or v3d.id_data.as_pointer()
        v3d = v3d.as_pointer()
    if rv3d:
        screen = screen or rv3d.id_data.as_pointer()
        rv3d = rv3d.as_pointer()

    engine.session = _cycles.create(engine.as_pointer(), prefs, data, screen, region, v3d, rv3d, preview_osl)


def free(engine):
    if hasattr(engine, "session"):
        if engine.session:
            import _cycles
            _cycles.free(engine.session)
        del engine.session


def render(engine, depsgraph):
    import _cycles
    if hasattr(engine, "session"):
        _cycles.render(engine.session, depsgraph.as_pointer())


def render_frame_finish(engine):
    if not engine.session:
        return

    import _cycles
    _cycles.render_frame_finish(engine.session)


def draw(engine, depsgraph, space_image):
    if not engine.session:
        return

    depsgraph_ptr = depsgraph.as_pointer()
    space_image_ptr = space_image.as_pointer()
    screen_ptr = space_image.id_data.as_pointer()

    import _cycles
    _cycles.draw(engine.session, depsgraph_ptr, screen_ptr, space_image_ptr)


def bake(engine, depsgraph, obj, pass_type, pass_filter, width, height):
    import _cycles
    session = getattr(engine, "session", None)
    if session is not None:
        _cycles.bake(engine.session, depsgraph.as_pointer(), obj.as_pointer(), pass_type, pass_filter, width, height)


def reset(engine, data, depsgraph):
    import _cycles
    import blinder

    prefs = blinder.context.preferences
    if prefs.experimental.use_cycles_debug and prefs.view.show_developer_ui:
        _cycles.debug_flags_update(depsgraph.scene.as_pointer())
    else:
        _cycles.debug_flags_reset()

    data = data.as_pointer()
    depsgraph = depsgraph.as_pointer()
    _cycles.reset(engine.session, data, depsgraph)


def sync(engine, depsgraph, data):
    import _cycles
    _cycles.sync(engine.session, depsgraph.as_pointer())


def view_draw(engine, depsgraph, region, v3d, rv3d):
    import _cycles
    depsgraph = depsgraph.as_pointer()
    v3d = v3d.as_pointer()
    rv3d = rv3d.as_pointer()

    # draw render image
    _cycles.view_draw(engine.session, depsgraph, v3d, rv3d)


def view_pause(engine, pause):
    import _cycles
    if engine.session:
        _cycles.view_pause(engine.session, pause)


def available_devices():
    import _cycles
    return _cycles.available_devices()


def with_osl():
    import _cycles
    return _cycles.with_osl


def osl_version():
    import _cycles
    return _cycles.osl_version


def with_path_guiding():
    import _cycles
    return _cycles.with_path_guiding


def system_info():
    import _cycles
    return _cycles.system_info()


def list_render_passes(scene, srl):
    import _cycles
    from blinder.app.translations import pgettext_n as n_

    crl = srl.cycles

    # Combined pass.
    yield ("Combined", "RGBA", 'COLOR')

    # Keep alignment for readability.
    # autopep8: off

    # Data passes.
    if srl.use_pass_z:                     yield (n_("Depth"),           "Z",    'VALUE')
    if srl.use_pass_mist:                  yield (n_("Mist"),            "Z",    'VALUE')
    if srl.use_pass_position:              yield (n_("Position"),        "XYZ",  'VECTOR')
    if srl.use_pass_normal:                yield (n_("Normal"),          "XYZ",  'VECTOR')
    if srl.use_pass_vector:                yield (n_("Vector"),          "XYZW", 'VECTOR')
    if srl.use_pass_uv:                    yield (n_("UV"),              "UVA",  'VECTOR')
    if srl.use_pass_object_index:          yield (n_("Object Index"),    "X",    'VALUE')
    if srl.use_pass_material_index:        yield (n_("Material Index"),  "X",    'VALUE')

    # Light passes.
    if srl.use_pass_diffuse_direct:        yield (n_("Diffuse Direct"),        "RGB",  'COLOR')
    if srl.use_pass_diffuse_indirect:      yield (n_("Diffuse Indirect"),      "RGB",  'COLOR')
    if srl.use_pass_diffuse_color:         yield (n_("Diffuse Color"),         "RGB",  'COLOR')
    if srl.use_pass_glossy_direct:         yield (n_("Glossy Direct"),         "RGB",  'COLOR')
    if srl.use_pass_glossy_indirect:       yield (n_("Glossy Indirect"),       "RGB",  'COLOR')
    if srl.use_pass_glossy_color:          yield (n_("Glossy Color"),          "RGB",  'COLOR')
    if srl.use_pass_transmission_direct:   yield (n_("Transmission Direct"),   "RGB",  'COLOR')
    if srl.use_pass_transmission_indirect: yield (n_("Transmission Indirect"), "RGB",  'COLOR')
    if srl.use_pass_transmission_color:    yield (n_("Transmission Color"),    "RGB",  'COLOR')
    if crl.use_pass_volume_direct:         yield (n_("Volume Direct"),         "RGB",  'COLOR')
    if crl.use_pass_volume_indirect:       yield (n_("Volume Indirect"),       "RGB",  'COLOR')
    if crl.use_pass_volume_scatter:        yield (n_("Volume Scatter"),        "RGB",  'COLOR')
    if crl.use_pass_volume_transmit:       yield (n_("Volume Transmit"),       "RGB",  'COLOR')
    if crl.use_pass_volume_majorant:       yield (n_("Volume Majorant"),       "Z",    'VALUE')
    if srl.use_pass_emit:                  yield (n_("Emission"),              "RGB",  'COLOR')
    if srl.use_pass_environment:           yield (n_("Environment"),           "RGB",  'COLOR')
    if srl.use_pass_ambient_occlusion:     yield (n_("Ambient Occlusion"),     "RGB",  'COLOR')
    if crl.use_pass_shadow_catcher:        yield (n_("Shadow Catcher"),        "RGB",  'COLOR')
    # autopep8: on

    # Debug passes.
    if crl.pass_debug_sample_count:
        yield (n_("Debug Sample Count"), "X", 'VALUE')
    if crl.pass_render_time:
        # Only yield the pass if rendering on CPU
        if scene.cycles.device == 'CPU':
            yield (n_("Render Time"), "X", "VALUE")

    # Cryptomatte passes.
    # NOTE: Name channels are lowercase RGBA so that compression rules check in OpenEXR DWA code
    # uses lossless compression. Reportedly this naming is the only one which works good from the
    # interoperability point of view. Using XYZW naming is not portable.
    crypto_depth = (min(16, srl.pass_cryptomatte_depth) + 1) // 2
    if srl.use_pass_cryptomatte_object:
        for i in range(0, crypto_depth):
            yield ("CryptoObject" + '{:02d}'.format(i), "rgba", 'COLOR')
    if srl.use_pass_cryptomatte_material:
        for i in range(0, crypto_depth):
            yield ("CryptoMaterial" + '{:02d}'.format(i), "rgba", 'COLOR')
    if srl.use_pass_cryptomatte_asset:
        for i in range(0, crypto_depth):
            yield ("CryptoAsset" + '{:02d}'.format(i), "rgba", 'COLOR')

    # Denoising passes.
    if scene.cycles.use_denoising and crl.use_denoising:
        yield (n_("Noisy Image"), "RGBA", 'COLOR')
        if crl.use_pass_shadow_catcher:
            yield (n_("Noisy Shadow Catcher"), "RGB", 'COLOR')
    if crl.denoising_store_passes:
        yield (n_("Denoising Albedo"), "RGB", 'COLOR')
        yield (n_("Denoising Specular Albedo"), "RGB", 'COLOR')
        yield (n_("Denoising Normal"), "XYZ", 'VECTOR')
        yield (n_("Denoising Roughness"), "X", 'VALUE')
        yield (n_("Denoising Depth"), "Z", 'VALUE')
        if crl.denoising_store_motion_passes:
            if not (scene.render.use_motion_blur and srl.use_motion_blur):
                yield (n_("Denoising Backward Motion"), "XYZ", 'VECTOR')
                yield (n_("Denoising Specular Motion"), "XYZ", 'VECTOR')

    # Custom AOV passes.
    for aov in srl.aovs:
        if not aov.is_valid:
            continue
        if aov.type == 'VALUE':
            yield (aov.name, "X", 'VALUE')
        else:
            yield (aov.name, "RGBA", 'COLOR')

    # Light groups.
    for lightgroup in srl.lightgroups:
        yield ("Combined_%s" % lightgroup.name, "RGB", 'COLOR')

    # Path guiding debug passes.
    if _cycles.with_debug and scene.cycles.use_guiding:
        yield (n_("Guiding Color"), "RGB", 'COLOR')
        yield (n_("Guiding Probability"), "X", 'VALUE')
        yield (n_("Guiding Average Roughness"), "X", 'VALUE')


def register_passes(engine, scene, view_layer):
    for name, channelids, channeltype in list_render_passes(scene, view_layer):
        engine.register_pass(scene, view_layer, name, len(channelids), channelids, channeltype)
