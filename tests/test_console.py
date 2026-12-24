"""Tests for the static console.

The console is plain HTML, CSS, and JavaScript with no build step, no
framework, and no external host. These tests check that the files are served
and that they do not reach outside this server.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from platos_engine_http.app import CONSOLE_DIR

CONSOLE_FILES = ("index.html", "app.js", "style.css")


@pytest.mark.parametrize("name", CONSOLE_FILES)
async def test_console_files_are_served(client, name: str):
    response = await client.get(f"/console/{name}")
    assert response.status_code == 200
    assert response.text


async def test_console_index_is_served(client):
    response = await client.get("/console/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    body = response.text
    assert "Plato's Engine console" in body
    assert "/console/app.js" in body
    assert "/console/style.css" in body


async def test_console_index_redirects_to_the_console_directory(client):
    response = await client.get("/console", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == "/console/"


@pytest.mark.parametrize("name", CONSOLE_FILES)
def test_console_files_reference_no_external_host(name: str):
    text = (Path(CONSOLE_DIR) / name).read_text(encoding="utf-8")
    assert "://" not in text
    assert 'src="//' not in text
    assert 'href="//' not in text
