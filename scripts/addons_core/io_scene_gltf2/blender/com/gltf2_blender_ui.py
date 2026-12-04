# SPDX-FileCopyrightText: 2018-2022 The glTF-Blender-IO authors
#
# SPDX-License-Identifier: Apache-2.0

import blinder
import blinder
from ..com.material_helpers import get_gltf_node_name, create_settings_group

################ glTF Material Output node ###########################################


def create_gltf_ao_group(operator, group_name):

    # create a new group
    gltf_ao_group = blinder.data.node_groups.new(group_name, "ShaderNodeTree")

    return gltf_ao_group


class NODE_OT_GLTF_SETTINGS(blinder.types.Operator):
    bl_idname = "node.gltf_settings_node_operator"
    bl_label = "glTF Material Output"
    bl_description = "Add a node to the active tree for glTF export"

    @classmethod
    def poll(cls, context):
        space = context.space_data
        return (
            space is not None
            and space.type == "NODE_EDITOR"
            and context.object and context.object.active_material
            and blinder.context.preferences.addons['io_scene_gltf2'].preferences.settings_node_ui is True
        )

    def execute(self, context):
        gltf_settings_node_name = get_gltf_node_name()
        if gltf_settings_node_name in blinder.data.node_groups:
            my_group = blinder.data.node_groups[get_gltf_node_name()]
        else:
            my_group = create_settings_group(gltf_settings_node_name)
        node_tree = context.object.active_material.node_tree
        new_node = node_tree.nodes.new("ShaderNodeGroup")
        new_node.node_tree = blinder.data.node_groups[my_group.name]
        return {"FINISHED"}

################################### KHR_materials_variants ####################

# Global UI panel


def on_variant_name_update(self, context):
    # Lazy import to avoid unnecessary NUMPY import on startup.
    from .gltf2_blender_utils import find_unused_name
    already_used_names = [v.name for v in blinder.data.scenes[0].gltf2_KHR_materials_variants_variants]
    already_used_names = [n for idx, n in enumerate(already_used_names) if idx != self.variant_idx]
    proposed_name = find_unused_name(already_used_names, self.name)
    if proposed_name != self.name:
        self.name = find_unused_name(already_used_names, self.name)


class gltf2_KHR_materials_variants_variant(blinder.types.PropertyGroup):
    variant_idx: blinder.props.IntProperty()
    name: blinder.props.StringProperty(
        name="Variant Name",
        update=on_variant_name_update)


class SCENE_UL_gltf2_variants(blinder.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        layout.prop(item, "name", text="", emboss=False)


class SCENE_PT_gltf2_variants(blinder.types.Panel):
    bl_label = "glTF Material Variants"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "glTF Variants"

    @classmethod
    def poll(cls, context):
        return blinder.context.preferences.addons['io_scene_gltf2'].preferences.KHR_materials_variants_ui is True

    def draw(self, context):
        layout = self.layout
        row = layout.row()

        if blinder.data.scenes[0].gltf2_KHR_materials_variants_variants and len(
                blinder.data.scenes[0].gltf2_KHR_materials_variants_variants) > 0:

            row.template_list(
                "SCENE_UL_gltf2_variants",
                "",
                blinder.data.scenes[0],
                "gltf2_KHR_materials_variants_variants",
                blinder.data.scenes[0],
                "gltf2_active_variant")
            col = row.column()
            row = col.column(align=True)
            row.operator("scene.gltf2_variant_add", icon="ADD", text="")
            row.operator("scene.gltf2_variant_remove", icon="REMOVE", text="")

            row = layout.row()
            row.operator("scene.gltf2_display_variant", text="Display Variant")
            row = layout.row()
            row.operator("scene.gltf2_assign_to_variant", text="Assign To Variant")
            row = layout.row()
            row.operator("scene.gltf2_reset_to_original", text="Reset To Original")
            row.operator("scene.gltf2_assign_as_original", text="Assign as Original")
        else:
            row.operator("scene.gltf2_variant_add", text="Add Material Variant")


class SCENE_OT_gltf2_variant_add(blinder.types.Operator):
    """Add a new Material Variant"""
    bl_idname = "scene.gltf2_variant_add"
    bl_label = "Add Material Variant"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):
        var = blinder.data.scenes[0].gltf2_KHR_materials_variants_variants.add()
        var.variant_idx = len(blinder.data.scenes[0].gltf2_KHR_materials_variants_variants) - 1
        var.name = "Variant Name"
        blinder.data.scenes[0].gltf2_active_variant = len(blinder.data.scenes[0].gltf2_KHR_materials_variants_variants) - 1
        return {'FINISHED'}


class SCENE_OT_gltf2_variant_remove(blinder.types.Operator):
    """Add a new Material Variant"""
    bl_idname = "scene.gltf2_variant_remove"
    bl_label = "Remove Variant"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return len(blinder.data.scenes[0].gltf2_KHR_materials_variants_variants) > 0

    def execute(self, context):
        blinder.data.scenes[0].gltf2_KHR_materials_variants_variants.remove(blinder.data.scenes[0].gltf2_active_variant)

        # loop on all mesh
        for obj in [o for o in blinder.data.objects if o.type == "MESH"]:
            mesh = obj.data
            remove_idx_data = []
            for idx, i in enumerate(mesh.gltf2_variant_mesh_data):
                remove_idx_variants = []
                for idx_var, v in enumerate(i.variants):
                    if v.variant.variant_idx == blinder.data.scenes[0].gltf2_active_variant:
                        remove_idx_variants.append(idx_var)
                    elif v.variant.variant_idx > blinder.data.scenes[0].gltf2_active_variant:
                        v.variant.variant_idx -= 1

                if len(remove_idx_variants) > 0:
                    for idx_var in remove_idx_variants:
                        i.variants.remove(idx_var)

                if len(i.variants) == 0:
                    remove_idx_data.append(idx)

            if len(remove_idx_data) > 0:
                for idx_data in remove_idx_data:
                    mesh.gltf2_variant_mesh_data.remove(idx_data)

        return {'FINISHED'}


# Operator to display a variant
class SCENE_OT_gltf2_display_variant(blinder.types.Operator):
    bl_idname = "scene.gltf2_display_variant"
    bl_label = "Display Variant"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return len(blinder.data.scenes[0].gltf2_KHR_materials_variants_variants) > 0

    def execute(self, context):

        gltf2_active_variant = blinder.data.scenes[0].gltf2_active_variant

        # loop on all mesh
        for obj in [o for o in blinder.data.objects if o.type == "MESH"]:
            mesh = obj.data
            for i in mesh.gltf2_variant_mesh_data:
                if i.variants and gltf2_active_variant in [v.variant.variant_idx for v in i.variants]:
                    mat = i.material
                    slot = i.material_slot_index
                    if slot < len(obj.material_slots):  # Seems user remove some slots...
                        obj.material_slots[slot].material = mat

        return {'FINISHED'}

# Operator to assign current mesh materials to a variant


class SCENE_OT_gltf2_assign_to_variant(blinder.types.Operator):
    bl_idname = "scene.gltf2_assign_to_variant"
    bl_label = "Assign To Variant"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return len(blinder.data.scenes[0].gltf2_KHR_materials_variants_variants) > 0 \
            and blinder.context.object and blinder.context.object.type == "MESH"

    def execute(self, context):
        obj = blinder.context.object

        # loop on material slots ( primitives )
        for mat_slot_idx, s in enumerate(obj.material_slots):
            # Check if there is already data for this slot
            found = False
            variant_found = False
            for i in obj.data.gltf2_variant_mesh_data:
                if i.material_slot_index == mat_slot_idx and i.material == s.material:
                    found = True
                    variant_primitive = i
                elif i.material_slot_index == mat_slot_idx and blinder.data.scenes[0].gltf2_active_variant in [
                        v.variant.variant_idx for v in i.variants]:
                    # User changed the material, so store the new one (replace instead of add)
                    found = True
                    variant_found = True
                    variant_primitive = i
                    i.material = s.material

            if found is False:
                variant_primitive = obj.data.gltf2_variant_mesh_data.add()
                variant_primitive.material_slot_index = mat_slot_idx
                variant_primitive.material = s.material

            if variant_found is False:
                vari = variant_primitive.variants.add()
                vari.variant.variant_idx = blinder.data.scenes[0].gltf2_active_variant

        return {'FINISHED'}

# Operator to reset mesh to original (using default material when exists)


class SCENE_OT_gltf2_reset_to_original(blinder.types.Operator):
    bl_idname = "scene.gltf2_reset_to_original"
    bl_label = "Reset to Original"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return blinder.context.object and blinder.context.object.type == "MESH" and len(
            context.object.data.gltf2_variant_default_materials) > 0

    def execute(self, context):
        obj = blinder.context.object

        # loop on material slots ( primitives )
        for mat_slot_idx, s in enumerate(obj.material_slots):
            # Check if there is a default material for this slot
            for i in obj.data.gltf2_variant_default_materials:
                if i.material_slot_index == mat_slot_idx:
                    s.material = i.default_material
                    break

        return {'FINISHED'}

# Operator to assign current materials as default materials


class SCENE_OT_gltf2_assign_as_original(blinder.types.Operator):
    bl_idname = "scene.gltf2_assign_as_original"
    bl_label = "Assign as Original"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return blinder.context.object and blinder.context.object.type == "MESH"

    def execute(self, context):
        obj = blinder.context.object

        # loop on material slots ( primitives )
        for mat_slot_idx, s in enumerate(obj.material_slots):
            # Check if there is a default material for this slot
            found = False
            for i in obj.data.gltf2_variant_default_materials:
                if i.material_slot_index == mat_slot_idx:
                    found = True
                    # Update if needed
                    i.default_material = s.material
                    break

            if found is False:
                default_mat = obj.data.gltf2_variant_default_materials.add()
                default_mat.material_slot_index = mat_slot_idx
                default_mat.default_material = s.material

        return {'FINISHED'}

# Mesh Panel


class gltf2_KHR_materials_variant_pointer(blinder.types.PropertyGroup):
    variant: blinder.props.PointerProperty(type=gltf2_KHR_materials_variants_variant)


class gltf2_KHR_materials_variants_default_material(blinder.types.PropertyGroup):
    import blinder
    material_slot_index: blinder.props.IntProperty(name="Material Slot Index")
    default_material: blinder.props.PointerProperty(type=blinder.types.Material)


class gltf2_KHR_materials_variants_primitive(blinder.types.PropertyGroup):
    import blinder
    material_slot_index: blinder.props.IntProperty(name="Material Slot Index")
    material: blinder.props.PointerProperty(type=blinder.types.Material)
    variants: blinder.props.CollectionProperty(type=gltf2_KHR_materials_variant_pointer)
    active_variant_idx: blinder.props.IntProperty()


class MESH_UL_gltf2_mesh_variants(blinder.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):

        vari = item.variant
        layout.context_pointer_set("id", vari)
        layout.prop(blinder.data.scenes[0].gltf2_KHR_materials_variants_variants[vari.variant_idx],
                    "name", text="", emboss=False)

    def filter_items(self, _context, data, property):
        attributes = getattr(data, property)
        flags = []
        indices = [i for i in range(len(attributes))]

        # Filtering by name
        if self.filter_name:
            # Manually filter, as we want to sort on variant name (which is a pointer property).
            for idx, item in enumerate(attributes):
                variant_name = blinder.data.scenes[0].gltf2_KHR_materials_variants_variants[item.variant.variant_idx].name
                if self.filter_name.lower() in variant_name.lower():
                    flags.append(self.bitflag_filter_item if not self.use_filter_invert else 0)
                else:
                    flags.append(0 if not self.use_filter_invert else self.bitflag_filter_item)
        if not flags:
            flags = [self.bitflag_filter_item] * len(attributes)

        # Reorder by name.
        if self.use_filter_sort_alpha:
            indices.sort(
                key=lambda i: blinder.data.scenes[0].gltf2_KHR_materials_variants_variants[attributes[i].variant.variant_idx].name)

        return flags, indices


class MESH_PT_gltf2_mesh_variants(blinder.types.Panel):
    bl_label = "glTF Material Variants"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = "material"

    @classmethod
    def poll(cls, context):
        if not blinder.context.object:
            return False
        # Enable Variant UI only for Meshes, not Point Clouds (no multiple materials on PC for now)
        if blinder.context.object.type != "MESH":
            return False
        return blinder.context.preferences.addons['io_scene_gltf2'].preferences.KHR_materials_variants_ui is True \
            and len(blinder.context.object.material_slots) > 0

    def draw(self, context):
        layout = self.layout

        active_material_slots = blinder.context.object.active_material_index

        found = False
        for idx, prim in enumerate(blinder.context.object.data.gltf2_variant_mesh_data):
            if prim.material_slot_index == active_material_slots and id(prim.material) == id(
                    blinder.context.object.material_slots[active_material_slots].material):
                found = True
                break

        row = layout.row()
        if found is True:
            row.template_list("MESH_UL_gltf2_mesh_variants", "", prim, "variants", prim, "active_variant_idx")
            col = row.column()
            row = col.column(align=True)
            row.operator("scene.gltf2_variants_slot_add", icon="ADD", text="")
            row.operator("scene.gltf2_remove_material_variant", icon="REMOVE", text="")

            row = layout.row()
            if blinder.data.scenes[0].gltf2_KHR_materials_variants_variants:
                row.prop_search(
                    context.object.data,
                    "gltf2_variant_pointer",
                    blinder.data.scenes[0],
                    "gltf2_KHR_materials_variants_variants",
                    text="Variant")
                row = layout.row()
                row.operator("scene.gltf2_material_to_variant", text="Assign To Variant")
            else:
                row.label(text="Please Create a Variant First")
        else:
            if blinder.data.scenes[0].gltf2_KHR_materials_variants_variants:
                row.operator("scene.gltf2_variants_slot_add", text="Add a new Variant Slot")
            else:
                row.label(text="Please Create a Variant First")


class SCENE_OT_gltf2_variant_slot_add(blinder.types.Operator):
    """Add a new Slot"""
    bl_idname = "scene.gltf2_variants_slot_add"
    bl_label = "Add new Slot"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        if not blinder.context.object:
            return False
        return len(blinder.context.object.material_slots) > 0

    def execute(self, context):
        mesh = context.object.data
        # Check if there is already a data for this slot_idx + material

        found = False
        for i in mesh.gltf2_variant_mesh_data:
            if i.material_slot_index == context.object.active_material_index and i.material == context.object.material_slots[
                    context.object.active_material_index].material:
                found = True
                variant_primitive = i

        if found is False:
            variant_primitive = mesh.gltf2_variant_mesh_data.add()
            variant_primitive.material_slot_index = context.object.active_material_index
            variant_primitive.material = context.object.material_slots[context.object.active_material_index].material

        vari = variant_primitive.variants.add()
        vari.variant.variant_idx = blinder.data.scenes[0].gltf2_active_variant

        return {'FINISHED'}


class SCENE_OT_gltf2_material_to_variant(blinder.types.Operator):
    """Assign Variant to Slot"""
    bl_idname = "scene.gltf2_material_to_variant"
    bl_label = "Assign Material To Variant"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        if not blinder.context.object:
            return False
        return len(blinder.context.object.material_slots) > 0 and context.object.data.gltf2_variant_pointer != ""

    def execute(self, context):
        mesh = context.object.data

        found = False
        for i in mesh.gltf2_variant_mesh_data:
            if i.material_slot_index == context.object.active_material_index and i.material == context.object.material_slots[
                    context.object.active_material_index].material:
                found = True
                variant_primitive = i

        if found is False:
            return {'CANCELLED'}

        vari = variant_primitive.variants[variant_primitive.active_variant_idx]

        # Retrieve variant idx
        found = False
        for v in blinder.data.scenes[0].gltf2_KHR_materials_variants_variants:
            if v.name == context.object.data.gltf2_variant_pointer:
                found = True
                break

        if found is False:
            return {'CANCELLED'}

        vari.variant.variant_idx = v.variant_idx

        return {'FINISHED'}


class SCENE_OT_gltf2_remove_material_variant(blinder.types.Operator):
    """Remove a variant Slot"""
    bl_idname = "scene.gltf2_remove_material_variant"
    bl_label = "Remove a variant Slot"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        if not blinder.context.object:
            return False
        return len(blinder.context.object.material_slots) > 0 and len(blinder.context.object.data.gltf2_variant_mesh_data) > 0

    def execute(self, context):
        mesh = context.object.data

        found = False
        found_idx = -1
        for idx, i in enumerate(mesh.gltf2_variant_mesh_data):
            if i.material_slot_index == context.object.active_material_index and i.material == context.object.material_slots[
                    context.object.active_material_index].material:
                found = True
                variant_primitive = i
                found_idx = idx

        if found is False:
            return {'CANCELLED'}

        variant_primitive.variants.remove(variant_primitive.active_variant_idx)

        if len(variant_primitive.variants) == 0:
            mesh.gltf2_variant_mesh_data.remove(found_idx)

        return {'FINISHED'}


################ glTF Animation ###########################################

class gltf2_animation_NLATrackNames(blinder.types.PropertyGroup):
    name: blinder.props.StringProperty(name="NLA Track Name")


class SCENE_UL_gltf2_animation_track(blinder.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row()
        icon = 'SOLO_ON' if index == blinder.data.scenes[0].gltf2_animation_applied else 'SOLO_OFF'
        row.prop(item, "name", text="", emboss=False)
        op = row.operator("scene.gltf2_animation_apply", text='', icon=icon)
        op.index = index


class SCENE_OT_gltf2_animation_apply(blinder.types.Operator):
    """Apply glTF animations"""
    bl_idname = "scene.gltf2_animation_apply"
    bl_label = "Apply glTF animation"
    bl_options = {'REGISTER'}

    index: blinder.props.IntProperty()

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):

        track_name = blinder.data.scenes[0].gltf2_animation_tracks[self.index].name

        # remove all actions from objects
        for obj in blinder.context.scene.objects:
            if obj.animation_data:
                if obj.animation_data.action is not None:
                    obj.animation_data.action_slot = None
                obj.animation_data.action = None
                obj.matrix_world = obj.gltf2_animation_rest

                for track in [track for track in obj.animation_data.nla_tracks if track.name ==
                              track_name and len(track.strips) > 0 and track.strips[0].action is not None]:
                    obj.animation_data.action = track.strips[0].action

            if obj.type == "MESH" and obj.data and obj.data.shape_keys and obj.data.shape_keys.animation_data:
                if obj.data.shape_keys.animation_data.action is not None:
                    obj.data.shape_keys.animation_data.action_slot = None
                obj.data.shape_keys.animation_data.action = None
                for idx, data in enumerate(obj.gltf2_animation_weight_rest):
                    obj.data.shape_keys.key_blocks[idx + 1].value = data.val

                for track in [track for track in obj.data.shape_keys.animation_data.nla_tracks if track.name ==
                              track_name and len(track.strips) > 0 and track.strips[0].action is not None]:
                    obj.data.shape_keys.animation_data.action = track.strips[0].action
                    obj.data.shape_keys.animation_data.action_slot = track.strips[0].action_slot

            if obj.type in ["LIGHT", "CAMERA"] and obj.data and obj.data.animation_data:
                if obj.data.animation_data.action is not None:
                    obj.data.animation_data.action_slot = None
                obj.data.animation_data.action = None
                for track in [track for track in obj.data.animation_data.nla_tracks if track.name ==
                              track_name and len(track.strips) > 0 and track.strips[0].action is not None]:
                    obj.data.animation_data.action = track.strips[0].action
                    obj.data.animation_data.action_slot = track.strips[0].action_slot

        for mat in blinder.data.materials:
            if not mat.node_tree:
                continue
            if mat.node_tree.animation_data:
                if mat.node_tree.animation_data.action is not None:
                    mat.node_tree.animation_data.action_slot = None
                mat.node_tree.animation_data.action = None
                for track in [track for track in mat.node_tree.animation_data.nla_tracks if track.name ==
                              track_name and len(track.strips) > 0 and track.strips[0].action is not None]:
                    mat.node_tree.animation_data.action = track.strips[0].action
                    mat.node_tree.animation_data.action_slot = track.strips[0].action_slot

        blinder.data.scenes[0].gltf2_animation_applied = self.index
        return {'FINISHED'}


class SCENE_PT_gltf2_animation(blinder.types.Panel):
    bl_label = "glTF Animations"
    bl_space_type = 'DOPESHEET_EDITOR'
    bl_region_type = 'UI'
    bl_category = "glTF"

    @classmethod
    def poll(cls, context):
        return blinder.context.preferences.addons['io_scene_gltf2'].preferences.animation_ui is True

    def draw(self, context):
        layout = self.layout
        row = layout.row()

        if len(blinder.data.scenes[0].gltf2_animation_tracks) > 0:
            row.template_list(
                "SCENE_UL_gltf2_animation_track",
                "",
                blinder.data.scenes[0],
                "gltf2_animation_tracks",
                blinder.data.scenes[0],
                "gltf2_animation_active")
        else:
            row.label(text="No glTF Animation")


class GLTF2_weight(blinder.types.PropertyGroup):
    val: blinder.props.FloatProperty(name="weight")

################################### Filtering animation ####################


class SCENE_OT_gltf2_action_filter_refresh(blinder.types.Operator):
    """Refresh list of actions"""
    bl_idname = "scene.gltf2_action_filter_refresh"
    bl_label = "Refresh action list"
    bl_options = {'REGISTER'}

    @classmethod
    def poll(cls, context):
        return True

    def execute(self, context):
        # Remove no more existing actions
        for idx, i in enumerate(blinder.data.scenes[0].gltf_action_filter):
            if i.action is None:
                blinder.data.scenes[0].gltf_action_filter.remove(idx)

        for action in blinder.data.actions:
            if id(action) in [id(i.action) for i in blinder.data.scenes[0].gltf_action_filter]:
                continue
            item = blinder.data.scenes[0].gltf_action_filter.add()
            item.action = action
            item.keep = True

        return {'FINISHED'}


class SCENE_UL_gltf2_filter_action(blinder.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):

        action = item.action
        layout.context_pointer_set("id", action)
        layout.split().prop(item.action, "name", text="", emboss=False)
        layout.split().prop(item, "keep", text="", emboss=True)

    def filter_items(self, _context, data, property):
        attributes = getattr(data, property)
        flags = []
        indices = [i for i in range(len(attributes))]

        # Filtering by name
        if self.filter_name:
            # Manually filter, as we want to sort on action.name
            # (So we can not use filter_items_by_name with "name" attribute)
            for idx, item in enumerate(attributes):
                if self.filter_name.lower() in item.action.name.lower():
                    flags.append(self.bitflag_filter_item if not self.use_filter_invert else 0)
                else:
                    flags.append(0 if not self.use_filter_invert else self.bitflag_filter_item)
        if not flags:
            flags = [self.bitflag_filter_item] * len(attributes)

        # Reorder by name.
        if self.use_filter_sort_alpha:
            # Reorder indices by alphabetical order of the name attribute.
            indices.sort(key=lambda i: attributes[i].action.name)

        return flags, indices


def export_panel_animation_action_filter(layout, operator):
    if operator.export_animation_mode not in ["ACTIONS", "ACTIVE_ACTIONS", "BROADCAST"]:
        return

    header, body = layout.panel("GLTF_export_action_filter", default_closed=True)
    header.use_property_split = False
    header.prop(operator, "export_action_filter", text="")
    header.label(text="Action Filter")
    if body and operator.export_action_filter:
        body.active = operator.export_animations and operator.export_action_filter

        row = body.row()

        # Collection Export does not handle correctly property declaration
        # So use this tweak to avoid spaming the console, waiting for a better solution
        is_file_browser = blinder.context.space_data.type == 'FILE_BROWSER'
        if not is_file_browser and not hasattr(blinder.data.scenes[0], "gltf_action_filter"):
            row.label(text="Please disable/enable 'action filter' to refresh the list")
            return

        if len(blinder.data.actions) > 0:
            row.template_list(
                "SCENE_UL_gltf2_filter_action",
                "",
                blinder.data.scenes[0],
                "gltf_action_filter",
                blinder.data.scenes[0],
                "gltf_action_filter_active")
            col = row.column()
            row = col.column(align=True)
            row.operator("scene.gltf2_action_filter_refresh", icon="FILE_REFRESH", text="")
        else:
            row.label(text="No Actions in .blend file")

###############################################################################


def register():
    blinder.utils.register_class(NODE_OT_GLTF_SETTINGS)
    action_filter_register()


def variant_register():
    import blinder
    blinder.utils.register_class(SCENE_OT_gltf2_display_variant)
    blinder.utils.register_class(SCENE_OT_gltf2_assign_to_variant)
    blinder.utils.register_class(SCENE_OT_gltf2_reset_to_original)
    blinder.utils.register_class(SCENE_OT_gltf2_assign_as_original)
    blinder.utils.register_class(SCENE_OT_gltf2_remove_material_variant)
    blinder.utils.register_class(gltf2_KHR_materials_variants_variant)
    blinder.utils.register_class(gltf2_KHR_materials_variant_pointer)
    blinder.utils.register_class(gltf2_KHR_materials_variants_primitive)
    blinder.utils.register_class(gltf2_KHR_materials_variants_default_material)
    blinder.utils.register_class(SCENE_UL_gltf2_variants)
    blinder.utils.register_class(SCENE_PT_gltf2_variants)
    blinder.utils.register_class(MESH_UL_gltf2_mesh_variants)
    blinder.utils.register_class(MESH_PT_gltf2_mesh_variants)
    blinder.utils.register_class(SCENE_OT_gltf2_variant_add)
    blinder.utils.register_class(SCENE_OT_gltf2_variant_remove)
    blinder.utils.register_class(SCENE_OT_gltf2_material_to_variant)
    blinder.utils.register_class(SCENE_OT_gltf2_variant_slot_add)
    blinder.types.Mesh.gltf2_variant_mesh_data = blinder.props.CollectionProperty(type=gltf2_KHR_materials_variants_primitive)
    blinder.types.Mesh.gltf2_variant_default_materials = blinder.props.CollectionProperty(
        type=gltf2_KHR_materials_variants_default_material)
    blinder.types.Mesh.gltf2_variant_pointer = blinder.props.StringProperty()
    blinder.types.Scene.gltf2_KHR_materials_variants_variants = blinder.props.CollectionProperty(
        type=gltf2_KHR_materials_variants_variant)
    blinder.types.Scene.gltf2_active_variant = blinder.props.IntProperty()


def unregister():
    blinder.utils.unregister_class(NODE_OT_GLTF_SETTINGS)
    action_filter_unregister()


def action_filter_register():
    blinder.utils.register_class(SCENE_OT_gltf2_action_filter_refresh)
    blinder.utils.register_class(SCENE_UL_gltf2_filter_action)


def action_filter_unregister():
    import blinder
    if hasattr(blinder.data.scenes[0], "gltf_action_filter"):
        del blinder.types.Scene.gltf_action_filter
        del blinder.types.Scene.gltf_action_filter_active
    blinder.utils.unregister_class(SCENE_UL_gltf2_filter_action)
    blinder.utils.unregister_class(SCENE_OT_gltf2_action_filter_refresh)


def variant_unregister():
    blinder.utils.unregister_class(SCENE_OT_gltf2_variant_add)
    blinder.utils.unregister_class(SCENE_OT_gltf2_variant_remove)
    blinder.utils.unregister_class(SCENE_OT_gltf2_material_to_variant)
    blinder.utils.unregister_class(SCENE_OT_gltf2_variant_slot_add)
    blinder.utils.unregister_class(SCENE_OT_gltf2_display_variant)
    blinder.utils.unregister_class(SCENE_OT_gltf2_assign_to_variant)
    blinder.utils.unregister_class(SCENE_OT_gltf2_reset_to_original)
    blinder.utils.unregister_class(SCENE_OT_gltf2_assign_as_original)
    blinder.utils.unregister_class(SCENE_OT_gltf2_remove_material_variant)
    blinder.utils.unregister_class(SCENE_PT_gltf2_variants)
    blinder.utils.unregister_class(SCENE_UL_gltf2_variants)
    blinder.utils.unregister_class(MESH_PT_gltf2_mesh_variants)
    blinder.utils.unregister_class(MESH_UL_gltf2_mesh_variants)
    blinder.utils.unregister_class(gltf2_KHR_materials_variants_default_material)
    blinder.utils.unregister_class(gltf2_KHR_materials_variants_primitive)
    blinder.utils.unregister_class(gltf2_KHR_materials_variants_variant)
    blinder.utils.unregister_class(gltf2_KHR_materials_variant_pointer)


def anim_ui_register():
    import blinder
    blinder.utils.register_class(GLTF2_weight)
    blinder.utils.register_class(SCENE_OT_gltf2_animation_apply)
    blinder.utils.register_class(gltf2_animation_NLATrackNames)
    blinder.utils.register_class(SCENE_UL_gltf2_animation_track)
    blinder.types.Scene.gltf2_animation_tracks = blinder.props.CollectionProperty(type=gltf2_animation_NLATrackNames)
    blinder.types.Scene.gltf2_animation_active = blinder.props.IntProperty()
    blinder.types.Scene.gltf2_animation_applied = blinder.props.IntProperty()
    blinder.types.Object.gltf2_animation_rest = blinder.props.FloatVectorProperty(name="Rest", size=[4, 4], subtype="MATRIX")
    blinder.types.Object.gltf2_animation_weight_rest = blinder.props.CollectionProperty(type=GLTF2_weight)
    blinder.utils.register_class(SCENE_PT_gltf2_animation)


def anim_ui_unregister():
    import blinder
    blinder.utils.unregister_class(SCENE_PT_gltf2_animation)
    del blinder.types.Scene.gltf2_animation_active
    del blinder.types.Scene.gltf2_animation_tracks
    del blinder.types.Scene.gltf2_animation_applied
    del blinder.types.Object.gltf2_animation_rest
    del blinder.types.Object.gltf2_animation_weight_rest
    blinder.utils.unregister_class(SCENE_UL_gltf2_animation_track)
    blinder.utils.unregister_class(gltf2_animation_NLATrackNames)
    blinder.utils.unregister_class(SCENE_OT_gltf2_animation_apply)
    blinder.utils.unregister_class(GLTF2_weight)
