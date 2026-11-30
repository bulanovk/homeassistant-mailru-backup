"""Recursive folder creation on Mail.ru Cloud (WebDAV)."""

from aiowebdav2.client import Client
from aiowebdav2.exceptions import ConflictError

from .paths import folder_chain


class FolderIsFileError(Exception):
    """Raised when a folder path is occupied by a regular file."""

    def __init__(self, path: str) -> None:
        """Store the offending path."""
        super().__init__(path)
        self.path = path


async def async_ensure_folder(client: Client, base_path: str) -> None:
    """Create every folder level of base_path that does not exist yet.

    Raises:
        FolderIsFileError: a path level exists as a file
        WebDavError: any other WebDAV error
    """
    for path in folder_chain(base_path):
        if await client.check(path):
            if not await client.is_dir(path):
                raise FolderIsFileError(path)
            continue
        try:
            await client.mkdir(path)
        except ConflictError:
            if not await client.is_dir(path):
                raise FolderIsFileError(path) from None
