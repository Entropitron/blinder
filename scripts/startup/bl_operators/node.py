# SPDX-FileCopyrightText: 2012-2023 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

from __future__ import annotations

import blinder
from blinder.types import (
    FileHandler,
    Operator,
    PropertyGroup,
)
from blinder.props import (
    BoolProperty,
    CollectionProperty,
    EnumProperty,
    FloatVectorProperty,
    StringProperty,
    IntProperty,
)
from mathutils import (
    Vector,
)

from blinder.app.translations import (
    pgettext_tip as tip_,
    pgettext_data as data_,
    pgettext_rpt as rpt_,
    pgettext_n as n_,
)


math_nodes = {
    "ShaderNodeMath",
    "ShaderNodeVectorMath",
    "FunctionNodeIntegerMath",
    "FunctionNodeBooleanMath",
    "FunctionNodeBitMath",
}

switch_nodes = {
    "GeometryNodeSwitch",
    "GeometryNodeMenuSwitch",
    "GeometryNodeIndexSwitch",
}

has_child_sockets = {
    "NodeCombineBundle",
    "NodeSeparateBundle",
}


def cast_value(source, target):
    source_type = source.type
    target_type = target.type

    if hasattr(source, "default_value"):
        value = source.default_value
    else:
        return None

    def to_bool(value):
        return value > 0

    def single_value_to_color(value):
        return Vector((value, value, value, 1.0))

    def single_value_to_vector(value):
        return Vector([value,] * len(target.default_value))

    def color_to_float(color):
        return (0.2126 * color[0]) + (0.7152 * color[1]) + (0.0722 * color[2])

    def vector_to_float(vector):
        return sum(vector) / len(vector)

    func_map = {
        ('VALUE', 'INT'): int,
        ('VALUE', 'BOOLEAN'): to_bool,
        ('VALUE', 'RGBA'): single_value_to_color,
        ('VALUE', 'VECTOR'): single_value_to_vector,
        ('INT', 'VALUE'): float,
        ('INT', 'BOOLEAN'): to_bool,
        ('INT', 'RGBA'): single_value_to_color,
        ('INT', 'VECTOR'): single_value_to_vector,
        ('BOOLEAN', 'VALUE'): float,
        ('BOOLEAN', 'INT'): int,
        ('BOOLEAN', 'RGBA'): single_value_to_color,
        ('BOOLEAN', 'VECTOR'): single_value_to_vector,
        ('RGBA', 'VALUE'): color_to_float,
        ('RGBA', 'INT'): lambda color: int(color_to_float(color)),
        ('RGBA', 'BOOLEAN'): lambda color: to_bool(color_to_float(color)),
        ('RGBA', 'VECTOR'): lambda color: color[:len(target.default_value)],
        ('VECTOR', 'VALUE'): vector_to_float,
        ('VECTOR', 'INT'): lambda vector: int(vector_to_float(vector)),
        # Even negative vectors get implicitly converted to True, hence `to_bool` is not used.
        ('VECTOR', 'BOOLEAN'): lambda vector: bool(vector_to_float(vector)),
        ('VECTOR', 'RGBA'): lambda vector: list(vector).extend([0.0] * (len(target.default_value) - len(vector)))
    }

    if source_type == target_type:
        return value

    cast_func = func_map.get((source_type, target_type))
    if cast_func is not None:
        return cast_func(value)

    return None


class NodeSetting(PropertyGroup):
    __slots__ = ()

    value: StringProperty(
        name="Value",
        description="Python expression to be evaluated "
        "as the initial node setting",
        default="",
    )


class NodeOperator:
    settings: CollectionProperty(
        name="Settings",
        description="Settings to be applied on the newly created node",
        type=NodeSetting,
        options={'SKIP_SAVE'},
    )

    # Deselect all nodes in the tree.
    @staticmethod
    def deselect_nodes(context):
        space = context.space_data
        tree = space.edit_tree
        for n in tree.nodes:
            n.select = False

    def create_node(self, context, node_type):
        space = context.space_data
        tree = space.edit_tree

        try:
            node = tree.nodes.new(type=node_type)
        except RuntimeError as ex:
            self.report({'ERROR'}, str(ex))
            return None

        node.select = True
        tree.nodes.active = node
        node.location = space.cursor_location
        return node

    def apply_node_settings(self, node):
        for setting in self.settings:
            # XXX catch exceptions here?
            value = eval(setting.value)
            node_data = node
            node_attr_name = setting.name

            # Support path to nested data.
            if '.' in node_attr_name:
                node_data_path, node_attr_name = node_attr_name.rsplit(".", 1)
                node_data = node.path_resolve(node_data_path)

            try:
                setattr(node_data, node_attr_name, value)
            except AttributeError as ex:
                self.report(
                    {'ERROR_INVALID_INPUT'},
                    rpt_("Node has no attribute {:s}").format(setting.name))
                print(str(ex))
                # Continue despite invalid attribute.
        return node


# Base class for node "Add" operators.
class NodeAddOperator(NodeOperator):
    use_transform: BoolProperty(
        name="Use Transform",
        description="Start transform operator after inserting the node",
        default=False,
    )

    @staticmethod
    def store_mouse_cursor(context, event):
        space = context.space_data
        tree = space.edit_tree

        # Convert mouse position to the View2D for later node placement.
        if context.region.type == 'WINDOW':
            area = context.area
            horizontal_pad = int(area.width / 10)
            vertical_pad = int(area.height / 10)

            inspace_x = min(max(horizontal_pad, event.mouse_region_x), area.width - horizontal_pad)
            inspace_y = min(max(vertical_pad, event.mouse_region_y), area.height - vertical_pad)
            # Convert mouse position to the View2D for later node placement.
            space.cursor_location_from_region(inspace_x, inspace_y)
        else:
            space.cursor_location = tree.view_center

    @classmethod
    def poll(cls, context):
        space = context.space_data
        # Needs active node editor and a tree to add nodes to.
        return (
            space and (space.type == 'NODE_EDITOR') and
            space.edit_tree and space.edit_tree.is_editable
        )

    # Default invoke stores the mouse position to place the node correctly
    # and optionally invokes the transform operator.
    def invoke(self, context, event):
        self.store_mouse_cursor(context, event)
        result = self.execute(context)

        if self.use_transform and ('FINISHED' in result):
            # Removes the node again if transform is canceled.
            blinder.ops.node.translate_attach_remove_on_cancel('INVOKE_DEFAULT')

        return result


class NodeSwapOperator(NodeOperator):
    properties_to_pass = (
        'color',
        'hide',
        'label',
        'mute',
        'parent',
        'show_options',
        'show_preview',
        'show_texture',
        'use_alpha',
        'use_clamp',
        'use_custom_color',
        "operation",
        "domain",
        "data_type",
        "image",
        "interpolation",
    )

    image_user_settings = (
        'frame_current',
        'frame_duration',
        'frame_offset',
        'frame_start',
        'tile',
        'use_auto_refresh',
        'use_cyclic',
    )

    id_prop_names = (
        'collection',
        'image',
        'material',
        'object',
    )

    @classmethod
    def poll(cls, context):
        if (context.area is None) or (context.area.type != "NODE_EDITOR"):
            return False

        if context.space_data.edit_tree is None:
            return False

        if context.space_data.edit_tree.library is not None:
            return False

        if len(context.selected_nodes) <= 0:
            cls.poll_message_set("No nodes selected.")
            return False

        return True

    def transfer_node_properties(self, old_node, new_node):
        for attr in self.properties_to_pass:
            if (attr in self.settings):
                continue

            if hasattr(old_node, attr) and hasattr(new_node, attr):
                try:
                    setattr(new_node, attr, getattr(old_node, attr))
                except (TypeError, ValueError):
                    pass

    def transfer_datablock_properties(self, old_node, new_node):
        for prop_name in self.id_prop_names:
            socket_name = prop_name.title()

            if hasattr(old_node, prop_name):
                prop = getattr(old_node, prop_name)
            else:
                socket = old_node.inputs.get(socket_name)
                if socket is not None:
                    prop = socket.default_value
                else:
                    continue

            try:
                if hasattr(new_node, prop_name):
                    setattr(new_node, prop_name, prop)
                else:
                    socket = new_node.inputs.get(socket_name)
                    if socket is not None:
                        socket.default_value = prop
            except (TypeError, ValueError):
                continue

    # NOTE: Node.image_user is read-only, so its properties are copied over one-by-one.
    def transfer_image_user_settings(self, old_node, new_node):
        image_user_attr = "image_user"

        if not (hasattr(old_node, image_user_attr) and hasattr(new_node, image_user_attr)):
            return

        old_image_user = getattr(old_node, image_user_attr)
        new_image_user = getattr(new_node, image_user_attr)

        for attr in self.image_user_settings:
            try:
                setattr(new_image_user, attr, getattr(old_image_user, attr))
            except (AttributeError, KeyError, TypeError):
                pass

    def transfer_input_values(self, old_node, new_node):
        both_math_nodes = (old_node.bl_idname in math_nodes) and (new_node.bl_idname in math_nodes)
        both_switch_nodes = (old_node.bl_idname in switch_nodes) and (new_node.bl_idname in switch_nodes)

        transfer_by_index = both_math_nodes or both_switch_nodes

        if transfer_by_index:
            for source_input, target_input in zip(old_node.inputs, new_node.inputs):

                new_value = cast_value(source=source_input, target=target_input)

                if new_value is not None:
                    target_input.default_value = new_value
        else:
            for input in old_node.inputs:
                try:
                    new_socket = new_node.inputs[input.name]
                    new_value = cast_value(source=input, target=new_socket)

                    settings_name = "inputs[\"{:s}\"].default_value".format(blinder.utils.escape_identifier(input.name))
                    already_defined = (settings_name in self.settings)

                    if (new_value is not None) and not already_defined:
                        new_socket.default_value = new_value

                except (AttributeError, KeyError, TypeError):
                    pass

    @staticmethod
    def transfer_links(tree, old_node, new_node, is_input):
        is_reroute = old_node.bl_idname == "NodeReroute"

        both_math_nodes = (old_node.bl_idname in math_nodes) and (new_node.bl_idname in math_nodes)
        both_switch_nodes = (old_node.bl_idname in switch_nodes) and (new_node.bl_idname in switch_nodes)

        transfer_by_index = both_math_nodes or both_switch_nodes

        if is_input:
            if transfer_by_index:
                for i, input in enumerate(old_node.inputs):
                    for link in input.links[:]:
                        try:
                            is_muted = link.is_muted
                            old_socket = link.from_socket
                            new_socket = new_node.inputs[i]

                            if new_socket.hide or not new_socket.enabled:
                                continue

                            new_link = tree.links.new(old_socket, new_socket)
                            new_link.is_muted = is_muted

                            if not new_link.is_valid:
                                tree.links.remove(new_link)

                        except IndexError:
                            pass
            elif is_reroute:
                # Transfer reroute input to the first compatible socket.
                input = old_node.inputs[0]
                new_socket = None
                for s in new_node.inputs:
                    if s.hide or not s.enabled:
                        continue
                    if s.type == input.type or cast_value(input, s) is not None:
                        new_socket = s
                        break
                if new_socket:
                    for link in input.links[:]:
                        is_muted = link.is_muted
                        new_link = tree.links.new(link.from_socket, new_socket)
                        new_link.is_muted = is_muted
            else:
                for input in old_node.inputs:
                    links = sorted(input.links, key=lambda link: link.multi_input_sort_id)

                    for link in links:
                        try:
                            is_muted = link.is_muted
                            new_socket = new_node.inputs[input.name]

                            if new_socket.hide or not new_socket.enabled:
                                continue

                            new_link = tree.links.new(link.from_socket, new_socket)
                            new_link.is_muted = is_muted
                        except KeyError:
                            pass

        else:
            if transfer_by_index:
                for i, output in enumerate(old_node.outputs):
                    for link in output.links[:]:
                        try:
                            is_muted = link.is_muted
                            new_socket = new_node.outputs[i]

                            if new_socket.hide or not new_socket.enabled:
                                continue

                            new_link = tree.links.new(new_socket, link.to_socket)
                            new_link.is_muted = is_muted
                        except IndexError:
                            pass
            elif is_reroute:
                # Find first compatible output socket.
                output = old_node.outputs[0]
                new_socket = None
                for s in new_node.outputs:
                    if s.hide or not s.enabled:
                        continue
                    if s.type == output.type or cast_value(s, output) is not None:
                        new_socket = s
                        break
                if new_socket:
                    # Transfer reroute outputs to chosen socket.
                    for link in output.links[:]:
                        is_muted = link.is_muted
                        is_multi_input = link.to_socket.is_multi_input

                        new_link = tree.links.new(new_socket, link.to_socket)
                        new_link.is_muted = is_muted

                        if is_multi_input:
                            new_link.swap_multi_input_sort_id(link)
            else:
                for output in old_node.outputs:
                    for link in output.links[:]:
                        try:
                            is_muted = link.is_muted
                            new_socket = new_node.outputs[output.name]

                            if new_socket.hide or not new_socket.enabled:
                                continue

                            is_multi_input = link.to_socket.is_multi_input

                            new_link = tree.links.new(new_socket, link.to_socket)
                            new_link.is_muted = is_muted

                            if is_multi_input:
                                new_link.swap_multi_input_sort_id(link)

                        except KeyError:
                            pass

    @staticmethod
    def get_switch_items(node):
        switch_type = node.bl_idname

        if switch_type == "GeometryNodeSwitch":
            return [node.inputs["False"], node.inputs["True"]]
        if switch_type == "GeometryNodeMenuSwitch":
            return node.enum_definition.enum_items
        if switch_type == "GeometryNodeIndexSwitch":
            return node.index_switch_items

        return None

    def transfer_switch_data(self, old_node, new_node):
        old_switch_items = self.get_switch_items(old_node)
        new_switch_items = self.get_switch_items(new_node)

        old_selector_value = old_node.inputs[0].default_value
        if old_node.bl_idname == "GeometryNodeMenuSwitch":
            if old_selector_value == '':
                old_selector_value = 0
            else:
                old_selector_value = next(i for i, item in enumerate(
                    old_switch_items) if item.name == old_selector_value)

        if new_node.bl_idname in {"GeometryNodeMenuSwitch", "GeometryNodeIndexSwitch"}:
            new_switch_items.clear()

            if old_node.bl_idname == "GeometryNodeSwitch":
                new_node.data_type = old_node.input_type

            if new_node.bl_idname == "GeometryNodeMenuSwitch":
                for i, old_item in enumerate(old_switch_items[:]):
                    if old_node.bl_idname == "GeometryNodeSwitch":
                        name = old_item.name
                    elif old_node.bl_idname in {"GeometryNodeMenuSwitch", "GeometryNodeIndexSwitch"}:
                        name = str(i)

                    new_switch_items.new(name)

            elif new_node.bl_idname == "GeometryNodeIndexSwitch":
                for old_item in old_switch_items[:]:
                    new_switch_items.new()

        elif new_node.bl_idname == "GeometryNodeSwitch":
            if old_node.bl_idname != "GeometryNodeSwitch":
                new_node.input_type = old_node.data_type

        if new_node.bl_idname == "GeometryNodeSwitch":
            new_node.inputs[0].default_value = bool(old_selector_value)
        elif new_node.bl_idname == "GeometryNodeMenuSwitch":
            new_node.inputs[0].default_value = str(old_selector_value)
        elif new_node.bl_idname == "GeometryNodeIndexSwitch":
            new_node.inputs[0].default_value = int(old_selector_value)


class SingleNodeOperator:
    @classmethod
    def description(cls, _context, properties):
        from nodeitems_builtins import node_tree_group_type

        nodetype = properties["type"]
        if nodetype in node_tree_group_type.values():
            for setting in properties.settings:
                if setting.name == "node_tree":
                    node_group = eval(setting.value)
                    if node_group.description:
                        return node_group.description
        bl_rna = blinder.types.Node.bl_rna_get_subclass(nodetype)
        if bl_rna is not None:
            return tip_(bl_rna.description)
        else:
            return ""


# Simple basic operator for adding a node.
class NODE_OT_add_node(NodeAddOperator, SingleNodeOperator, Operator):
    """Add a node to the active tree"""
    bl_idname = "node.add_node"
    bl_label = "Add Node"
    bl_options = {'REGISTER', 'UNDO'}

    type: StringProperty(
        name="Node Type",
        description="Node type",
    )

    visible_output: StringProperty(
        name="Output Name",
        description="If provided, all outputs that are named differently will be hidden",
        options={'SKIP_SAVE'},
    )

    # Default execute simply adds a node.
    def execute(self, context):
        if self.properties.is_property_set("type"):
            self.deselect_nodes(context)
            if node := self.create_node(context, self.type):
                self.apply_node_settings(node)
                if self.visible_output:
                    for socket in node.outputs:
                        if socket.name != self.visible_output:
                            socket.hide = True
            return {'FINISHED'}
        else:
            return {'CANCELLED'}


classes = (
    NodeSetting,
    NODE_OT_add_node,
)
