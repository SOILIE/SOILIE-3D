"""Fixed camera-only background; leave world, materials and lighting unchanged."""
from modules.color_sampling import srgb_channel_to_linear

BACKGROUND_RGB = (32, 32, 32)
BACKGROUND_HEX = "#202020"
AMBIENT_LINEAR = 0.025  # Uniform neutral fill for dark-object legibility.


def configure_scene_background(scene):
    """Composite behind transparent film, keeping all existing light sources."""
    scene.render.film_transparent = True
    if scene.use_nodes and scene.node_tree.nodes.get("SOILIE Neutral Background"):
        return
    if scene.use_nodes and scene.node_tree.nodes:
        raise ValueError("Unexpected compositor graph; do not replace existing image processing")
    scene.use_nodes = True
    graph = scene.node_tree
    graph.nodes.clear()
    layers = graph.nodes.new("CompositorNodeRLayers")
    over = graph.nodes.new("CompositorNodeAlphaOver")
    over.name = "SOILIE Neutral Background"
    over.inputs[0].default_value = 1.0
    # Standard display view uses scene exposure and display gamma. Invert
    # these for the backdrop only, rather than regrading foreground materials.
    view = scene.view_settings
    if view.view_transform != "Standard":
        raise ValueError("Neutral backdrop requires the pinned Standard display transform")
    code = (BACKGROUND_RGB[0] / 255.0) ** view.gamma * 255.0
    level = srgb_channel_to_linear(code) / (2.0 ** view.exposure)
    over.inputs[1].default_value = (level, level, level, 1.0)
    composite = graph.nodes.new("CompositorNodeComposite")
    graph.links.new(layers.outputs["Image"], over.inputs[2])
    graph.links.new(over.outputs["Image"], composite.inputs["Image"])


def neutralize_ambient_world(scene):
    """Use a fixed achromatic fill independent of camera backdrop.

    The camera backdrop remains a separate compositor operation, not a source
    of lighting. A low neutral fill avoids tinting pixel-derived colors and keeps shadowed surfaces legible.
    Local lamps and windows retain their modeled lights.
    """
    world = scene.world
    if world is None or world.use_nodes:
        raise ValueError("Expected the pinned non-node ambient world")
    world.color = (AMBIENT_LINEAR,) * 3
