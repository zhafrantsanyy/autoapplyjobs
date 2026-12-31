"""Tes tidak boleh membaca atau membuat profile.yaml/screening.yaml asli milik pengguna."""
from __future__ import annotations

import pytest

import core


@pytest.fixture(autouse=True)
def _user_files_in_tmp(tmp_path_factory, monkeypatch):
    monkeypatch.setattr(core, "HERE", tmp_path_factory.mktemp("autoapply"))
