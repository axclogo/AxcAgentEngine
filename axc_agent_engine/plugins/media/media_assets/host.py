"""Explicit host-owned asset-library entry points. 显式宿主素材库入口。"""

from .contracts import ASSETS, AssetImport, AssetLibraryPort, AssetRecord
from .plugin import MediaAssetsPlugin, assets_plugin
from .store import SQLiteAssetStore

__all__ = [
	"ASSETS",
	"AssetImport",
	"AssetLibraryPort",
	"AssetRecord",
	"MediaAssetsPlugin",
	"SQLiteAssetStore",
	"assets_plugin",
]
