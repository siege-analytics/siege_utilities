Remote File Operations
======================

The ``siege_utilities.files.remote`` module fetches files from remote URLs over
HTTP(S): download with a progress bar, probe a URL before downloading, and
derive a local path from a URL. It is a download client, not an SSH/remote-shell
client — the earlier ``ssh_connect`` / ``execute_remote_command`` /
``copy_file_remote`` / ``list_remote_files`` helpers were removed.

Module Overview
---------------

.. automodule:: siege_utilities.files.remote
   :members:
   :show-inheritance:

Usage
-----

``download_file`` streams a URL to a local path and returns the path;
``download_file_with_retry`` wraps it with automatic retries. ``is_downloadable``
and ``get_file_info`` inspect a URL (via a ``HEAD`` request) without downloading,
and ``generate_local_path_from_url`` derives a local filename from a URL.

.. code-block:: python

   from siege_utilities.files.remote import (
       download_file, download_file_with_retry, is_downloadable,
       get_file_info, generate_local_path_from_url,
   )

   url = "https://example.com/data/export.csv"

   if is_downloadable(url):
       info = get_file_info(url)                     # {'content_type': ..., 'size': ...}
       dest = generate_local_path_from_url(url, "downloads")
       path = download_file_with_retry(url, dest, max_retries=3)
       print(f"saved to {path} ({info})")

TLS verification is on by default (``verify_ssl=True``). Pass
``allow_insecure_fallback=True`` only when you must retry an otherwise-failing
host without verification, and know the risk.
