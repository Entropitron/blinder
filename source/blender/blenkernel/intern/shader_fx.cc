/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Grease pencil shader effects are not evaluated. Blend files still read the
 * stored structs so older files stay aligned, then the effects are dropped.
 */

#include "MEM_guardedalloc.h"

#include "BLD_listbase.hh"
#include "BLD_shader_fx_types.h"

#include "BLK_shader_fx.hh"

#include "BLO_read_write.hh"

namespace blinder {

static size_t shaderfx_struct_size(const ShaderFxType type)
{
  switch (type) {
    case eShaderFxType_None:
      return sizeof(ShaderFxData);
    case eShaderFxType_Blur:
      return sizeof(BlurShaderFxData);
    case eShaderFxType_Flip:
      return sizeof(FlipShaderFxData);
    case eShaderFxType_Light_deprecated:
      return sizeof(ShaderFxData);
    case eShaderFxType_Pixel:
      return sizeof(PixelShaderFxData);
    case eShaderFxType_Swirl:
      return sizeof(SwirlShaderFxData);
    case eShaderFxType_Wave:
      return sizeof(WaveShaderFxData);
    case eShaderFxType_Rim:
      return sizeof(RimShaderFxData);
    case eShaderFxType_Colorize:
      return sizeof(ColorizeShaderFxData);
    case eShaderFxType_Shadow:
      return sizeof(ShadowShaderFxData);
    case eShaderFxType_Glow:
      return sizeof(GlowShaderFxData);
    case NUM_SHADER_FX_TYPES:
      break;
  }
  return sizeof(ShaderFxData);
}

bool BLK_shaderfx_has_gpencil(const Object * /*ob*/)
{
  return false;
}

void BLK_shaderfx_init() {}

ShaderFxData *BLK_shaderfx_new(ShaderFxType /*type*/)
{
  return nullptr;
}

void BLK_shaderfx_free_ex(ShaderFxData *fx, const int /*flag*/)
{
  if (fx == nullptr) {
    return;
  }
  if (fx->error) {
    MEM_delete(fx->error);
  }
  MEM_delete(fx);
}

void BLK_shaderfx_free(ShaderFxData *fx)
{
  BLK_shaderfx_free_ex(fx, 0);
}

void BLK_shaderfx_unique_name(ListBaseT<ShaderFxData> * /*shaders*/, ShaderFxData * /*fx*/) {}

bool BLK_shaderfx_depends_ontime(ShaderFxData * /*fx*/)
{
  return false;
}

const ShaderFxTypeInfo *BLK_shaderfx_get_info(ShaderFxType /*type*/)
{
  return nullptr;
}

bool BLK_shaderfx_is_nonlocal_in_liboverride(const Object * /*ob*/, const ShaderFxData * /*shaderfx*/)
{
  return false;
}

void BLK_shaderfxType_panel_id(ShaderFxType /*type*/, char *r_idname)
{
  if (r_idname != nullptr) {
    r_idname[0] = '\0';
  }
}

void BLK_shaderfx_panel_expand(ShaderFxData * /*fx*/) {}

void BLK_shaderfx_copydata_generic(const ShaderFxData * /*fx_src*/, ShaderFxData * /*fx_dst*/) {}

void BLK_shaderfx_copydata_ex(ShaderFxData * /*fx*/, ShaderFxData * /*target*/, const int /*flag*/)
{
}

void BLK_shaderfx_copydata(ShaderFxData *fx, ShaderFxData *target)
{
  BLK_shaderfx_copydata_ex(fx, target, 0);
}

void BLK_shaderfx_copy(ListBaseT<ShaderFxData> *dst, const ListBaseT<ShaderFxData> * /*src*/)
{
  if (dst != nullptr) {
    dst->clear_no_delete();
  }
}

ShaderFxData *BLK_shaderfx_findby_type(Object * /*ob*/, ShaderFxType /*type*/)
{
  return nullptr;
}

void BLK_shaderfx_foreach_ID_link(Object * /*ob*/, ShaderFxIDWalkFunc /*walk*/, void * /*user_data*/)
{
}

ShaderFxData *BLK_shaderfx_findby_name(Object * /*ob*/, const char * /*name*/)
{
  return nullptr;
}

void BLK_shaderfx_blend_write(BlendWriter * /*writer*/, ListBaseT<ShaderFxData> * /*fxbase*/) {}

void BLK_shaderfx_blend_read_data(BlendDataReader *reader, ListBaseT<ShaderFxData> *lb, Object * /*ob*/)
{
  if (lb == nullptr) {
    return;
  }

  BLO_read_struct_list_with_type_size<ShaderFxData>(reader, lb, [](const ShaderFxData &fx) {
    return shaderfx_struct_size(ShaderFxType(fx.type));
  });

  while (ShaderFxData *fx = static_cast<ShaderFxData *>(BLD_pophead(lb))) {
    BLK_shaderfx_free(fx);
  }
}

}  // namespace blinder
