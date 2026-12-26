"""Pinned release inputs for the built-in Piper voices.

Upstream: https://huggingface.co/rhasspy/piper-voices/tree/496a42ec36e99a5b544de784a102fbbb35b9967d
Model SHA-256 from the pinned tree API's lfs.oid; config SHA-256 of the
actual HTTPS-pinned config bytes. Sizes checked against the tree API.
"""
import re

PIPER_REVISION = "496a42ec36e99a5b544de784a102fbbb35b9967d"

# model size, model SHA-256, config size, config SHA-256
PINNED_VOICES: dict[str, tuple[int, str, int, str]] = {
    'de_DE-kerstin-medium': (
        63221984, 'c56d70475fb99248a20e60dafbcd107475e60d7e01deec18ba65201d288d015d',
        6390, 'cf620f4fa16400f7e49d16b08fda3979d50f12d245870c0657e3b2e7ebf05081',
    ),
    'de_DE-thorsten-high': (
        113895201, '9df1c43c61149ef9b39e618e2b861fbe41e1fcea9390b2dac62e8761573ea4f1',
        4875, '6de734444e4c3f9e33b7ebe2746dbc19b71e85f613e79c65acf623200b99a76a',
    ),
    'de_DE-thorsten_emotional-medium': (
        76766131, 'ac8452dff937ed5f796618f1752f808c725af386962248ad1f15413a4ffb09fc',
        6471, '2f5517a5f92c5b6493851a75179cab8ecd3dd8b20e691a4f7fddfe7299fff9ac',
    ),
    'en_GB-alba-medium': (
        63221984, '1f9da809b6da1ef4190bb5dd6cce4f4af803274539e9cf9e0693085150bac3d7',
        6295, 'ed4b1f015a8aae5eb26d4bdeed7b712c660f5698a0dd954aa6df9c8be60b900b',
    ),
    'en_US-kathleen-medium': (
        63221984, '173115e17ff8efb7aa895a4957fb0bccf7c6d9048d82f8c5821902a68f959cc3',
        6285, '9cb87b28715abfe6d73a70df52283fe29849950ecce74d2c36556db91d93c124',
    ),
    'en_US-lessac-medium': (
        63201294, '5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f',
        4885, 'efe19c417bed055f2d69908248c6ba650fa135bc868b0e6abb3da181dab690a0',
    ),
    'es_MX-claude-high': (
        63122309, '3ef40a71ea63852cd8ab7e6fa7d2ecdcfa67a0b47c9c48e3f10e02ee02083ea0',
        4963, '1afc81f703c0e4cb3b4d7c0dca096b8b54a98806807f0170cf5eb5557723c12d',
    ),
    'fr_FR-siwis-medium': (
        63221984, 'b1d946fd68d0347155fa59bce0a018924abbef3c1561181db45ca463d83963ef',
        6369, '3b3efdbcdcae930c40d8255527170ec5c87bf05e510b67f53d75fd028df40f43',
    ),
    'fr_FR-tom-medium': (
        63511038, 'bf65074ccdeeeeaa832e75edb1c0a513c01c9a972bdf085ff8a6e71ea234fd41',
        4959, '2f7f885ad5a0aad802e3cc24e4f57239febdcb142b4876de5d238094674361cc',
    ),
    'it_IT-paola-medium': (
        63221984, 'f9b8658aa8c01f8280aa88488f6e7643a639b6225a81514c40440a01f6364a20',
        6114, '10e46e8534dd2d4051f1534ba6542f189f854454acea44a6d45ff464a83260fa',
    ),
    'it_IT-serena-medium': (
        63516051, 'fe4e26b2c1236e2a44d2e295cad564d94a0d8b0a9fca1ccdfd70dd4af3116eb5',
        5254, '14cb4995874138b2792ae07753b5540942124761af9ae6609f9b520f28837881',
    ),
    'nl_BE-nathalie-medium': (
        63221984, '2f12aea027806c24a0e9fb00080d2ee4cb0954604cc74e2fcdfe40b5d1015a09',
        6251, 'eb3acc456a61317d72c34a5ca97a047e60a6e7b8b31a9b9cb9318d5217374034',
    ),
    'pt_BR-cadu-medium': (
        63221984, 'd5a662e3f606d5a49dd29ba9ce90c304ae45dd9543f8b0c773bcb0de282499de',
        6256, '28c27ae86debf5e304176c5be533bbb3a483e456f42272eeb7dbfede48dae741',
    ),
    'pt_BR-faber-medium': (
        63221984, '75e913eb463db0b6ac7ddf68d3e4c9ac19ace36dc3b710a81039b448352b8ffc',
        6257, '6b6801319e5a70aa4d75c63343515f55d1cd671ecd1ac511586bc16216812261',
    ),
    'ru_RU-denis-medium': (
        63221984, '879bc365cb14d1380e3f5ed6044162ccf54c99f6161871569b7f830aec3ce841',
        6196, '5891b94580ae739a8cdc5d17591db6800333f85164d13599aca893883d99b9eb',
    ),
    'ru_RU-dmitri-medium': (
        63221984, '9ed9941bac7373f2ec1be36627e0e71a349a59ca5522d4363fd50701db05193a',
        6197, 'c3741c9c1558fc38e902fd80d39155c32a7d019d7d17e3a43eac66b7bd3fbe09',
    ),
    'ru_RU-irina-medium': (
        63221984, '4b728cb782e535c3042df35a7f29c08a720e72ceb3ad681d5bc786db4011fadd',
        6142, 'f525573fbc96f2f8c07cb4a1299496bd1aee3b807c81a27f408a6a282310491f',
    ),
}


URL_FORMAT = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/{revision}/"
    "{lang_family}/{lang_code}/{voice_name}/{voice_quality}/"
    "{lang_code}-{voice_name}-{voice_quality}{extension}?download=true"
)
_PIPER_PATTERN = re.compile(
    r"(?P<family>[a-z]{2,3})_(?P<region>[A-Z]{2,3})-"
    r"(?P<name>[A-Za-z0-9][A-Za-z0-9_-]{0,70})-(?P<quality>x_low|low|medium|high)"
)


def _parse_voice_id(voice_id: str) -> tuple[str, str, str, str] | None:
    """Split a canonical Piper identifier into safe URL path segments."""
    match = _PIPER_PATTERN.fullmatch(voice_id)
    if match is None:
        return None
    family, region, name, quality = match.groups()
    return family, f"{family}_{region}", name, quality


def piper_urls(voice_id: str, download_url: str | None = None) -> tuple[str, str]:
    """Build the pinned upstream URLs, never a caller-controlled download origin."""
    parsed = _parse_voice_id(voice_id)
    if parsed is None:
        raise ValueError(f"Invalid Piper voice identifier: {voice_id!r}")
    lang_family, lang_code, name, quality = parsed

    def canonical(extension: str, revision: str) -> str:
        return URL_FORMAT.format(
            revision=revision, lang_family=lang_family, lang_code=lang_code,
            voice_name=name, voice_quality=quality, extension=extension,
        )

    onnx_url = canonical(".onnx", PIPER_REVISION)
    # The shipped index has a legacy /main/ URL; use the pinned equivalent.
    # Do not silently allow other owners, paths or additional query parameters.
    if download_url not in (None, onnx_url, canonical(".onnx", "main")):
        raise ValueError("The Piper model must come from its canonical upstream path")
    return onnx_url, canonical(".onnx.json", PIPER_REVISION)


def is_catalog_asset(url: str, size: int | None, digest: str | None) -> bool:
    """Only exact revision URLs and byte-for-byte catalog pins get the Piper budget."""
    if type(size) is not int or size <= 0 or digest is None:
        return False
    for voice_id, pin in PINNED_VOICES.items():
        if (size, digest) == pin[:2] and url == piper_urls(voice_id)[0]:
            return True
        if (size, digest) == pin[2:] and url == piper_urls(voice_id)[1]:
            return True
    return False
