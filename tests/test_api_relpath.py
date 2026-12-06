"""A resource-relative path is accepted with or without its leading slash.

The path builders concatenate straight onto the resource root, so an
unprefixed relpath used to yield ".../my-plotconfig/type".
"""

import io
from contextlib import redirect_stdout

import pytest
import requests_mock as rm_mod

from novem import Job
from novem.code import Space
from novem.vis.plot import Plot

API_ROOT = "https://api.novem.io/v1/"


def mk(cls, **kwargs):
    return cls("res", api_root=API_ROOT, ignore_config=True, create=False, token="nbt-toktok", **kwargs)


@pytest.fixture
def plot():
    return mk(Plot)


@pytest.fixture
def job():
    return mk(Job)


@pytest.fixture
def space():
    return mk(Space)


def urls_for(requests_mock, method, call):
    """Return the URL produced with and without a leading slash."""
    requests_mock.register_uri(method, rm_mod.ANY, text="", status_code=200)
    call("config/type")
    without = requests_mock.last_request.url
    call("/config/type")
    with_ = requests_mock.last_request.url
    return without, with_


@pytest.mark.parametrize("res", ["plot", "job", "space"])
@pytest.mark.parametrize(
    "method,attr",
    [("GET", "api_read"), ("DELETE", "api_delete"), ("PUT", "api_create")],
)
def test_relpath_slash_optional(request, requests_mock, res, method, attr):
    obj = request.getfixturevalue(res)
    without, with_ = urls_for(requests_mock, method, getattr(obj, attr))
    assert without == with_
    assert "restconfig" not in without


@pytest.mark.parametrize("res", ["plot", "job", "space"])
def test_relpath_slash_optional_on_write(request, requests_mock, res):
    obj = request.getfixturevalue(res)
    without, with_ = urls_for(requests_mock, "POST", lambda p: obj.api_write(p, "value"))
    assert without == with_
    assert "restconfig" not in without


def test_relpath_slash_optional_on_read_bytes(plot, requests_mock):
    without, with_ = urls_for(requests_mock, "GET", plot.api_read_bytes)
    assert without == with_


def test_empty_relpath_addresses_the_resource_root(job, requests_mock):
    """_path("") is the resource itself and must not gain a trailing slash."""
    assert job._path("") == f"{API_ROOT}code/jobs/res"


@pytest.mark.parametrize("cls,base", [(Plot, "vis/plots/res"), (Job, "code/jobs/res"), (Space, "code/spaces/res")])
def test_other_user_writes_go_to_user_path(requests_mock, cls, base):
    """Reads, writes and deletes on another user's resource target their namespace;
    the server's share permissions decide. Creates are never sent."""
    obj = mk(cls, user="other")
    requests_mock.register_uri(rm_mod.ANY, rm_mod.ANY, text="", status_code=200)

    obj.api_read("config/type")
    obj.api_write("config/type", "value")
    obj.api_delete("config/type")
    obj.api_create("shared/public")  # beneath the resource: the server decides

    out = io.StringIO()
    with redirect_stdout(out):
        obj.api_create("")  # the resource itself: never sent
        obj.api_create("/")
    assert out.getvalue().count("Skipping create") == 2

    sent = [(r.method, r.url) for r in requests_mock.request_history]
    url = f"{API_ROOT}users/other/{base}/config/type"
    share = f"{API_ROOT}users/other/{base}/shared/public"
    assert sent == [("GET", url), ("POST", url), ("DELETE", url), ("PUT", share)]


@pytest.mark.parametrize("cls", [Plot, Job, Space])
def test_other_user_constructor_does_not_create(requests_mock, cls):
    requests_mock.register_uri(rm_mod.ANY, rm_mod.ANY, text="", status_code=200)
    out = io.StringIO()
    with redirect_stdout(out):
        cls("res", api_root=API_ROOT, ignore_config=True, token="nbt-toktok", user="other")
    assert requests_mock.request_history == []
    assert out.getvalue() == ""


@pytest.mark.parametrize("status", [404, 403])
@pytest.mark.parametrize("cls", [Plot, Job, Space])
def test_other_user_write_refused_by_server_raises(requests_mock, cls, status):
    # the server refuses with 404 or 403 depending on the resource type
    from novem.exceptions import NovemException

    obj = mk(cls, user="other")
    requests_mock.register_uri(rm_mod.ANY, rm_mod.ANY, status_code=status, json={"message": "refused"})

    with pytest.raises(NovemException):
        obj.api_write("config/type", "value")
    with pytest.raises(NovemException):
        obj.api_delete("config/type")
