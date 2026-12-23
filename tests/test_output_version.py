"""The extractors manager calls outputs of an older output format outdated, so its normal extract rewrites them."""

from heat3d_ext_reforger.app.manifest import older
from heat3d_ext_reforger.standalone_spec import SPEC


def test_older_outputs_are_outdated():
    # maps and model packs of 0.12.0 (trees without their textures) are written again by the app's extract
    for g in SPEC.games:
        assert older("0.9.0", g.output_version), g.key
        assert older("0.12.0", g.output_version), g.key
        assert not older("0.12.1", g.output_version), g.key
