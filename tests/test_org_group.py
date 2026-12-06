import configparser
import json
import os
import re
from functools import partial

from novem import Org


def test_org_group_config_prop(requests_mock):
    org_id = "test_org"

    org_group_id = "test_org_group"
    org_group_name = "long group test name"
    org_group_description = "long group test description"

    base = os.path.dirname(os.path.abspath(__file__))
    config_file = f"{base}/test.conf"

    config = configparser.ConfigParser()
    config.read(config_file)
    api_root = config["general"]["api_root"]

    gcheck = {
        "create": False,
        "desc": False,
        "name": False,
        "is_open": False,
        "allow_inbound_mail": False,
        "mail_verify_dkim": False,
        "mail_verify_spf": False,
        "show_description": False,
        "show_members": False,
        "show_profile": False,
    }

    cache = {
        "desc": "NA",
        "name": "NA",
        "is_open": "no",
        "allow_inbound_mail": "no",
        "mail_verify_dkim": "no",
        "mail_verify_spf": "no",
        "show_description": "no",
        "show_members": "no",
        "show_profile": "no",
    }

    def verify_write(key, val, request, context):
        gcheck[key] = True
        cache[key] = val
        assert request.text == val
        return ""

    def verify_read(key, val, request, context):
        gcheck[key] = True
        return cache[key]

    def verify_create(request, context):
        gcheck["create"] = True
        return ""

    # Plot creation endpoint
    requests_mock.register_uri(
        "put",
        f"{api_root}admin/orgs/{org_id}",
        text=verify_create,
    )

    requests_mock.register_uri(
        "put",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}",
        text=verify_create,
    )

    # basic config settings
    requests_mock.register_uri(
        "post",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/name",
        text=partial(verify_write, "name", org_group_name),
    )
    requests_mock.register_uri(
        "get",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/name",
        text=partial(verify_read, "name", org_group_name),
    )

    requests_mock.register_uri(
        "post",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/description",
        text=partial(verify_write, "desc", org_group_description),
    )

    requests_mock.register_uri(
        "get",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/description",
        text=partial(verify_read, "desc", org_group_description),
    )

    # basic config options
    for opt in [
        "allow_inbound_mail",
        "mail_verify_dkim",
        "mail_verify_spf",
        "is_open",
        "show_description",
        "show_members",
        "show_profile",
    ]:
        requests_mock.register_uri(
            "post",
            f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/options/{opt}",
            text=partial(verify_write, opt, "yes"),
        )
        requests_mock.register_uri(
            "get",
            f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/options/{opt}",
            text=partial(verify_read, opt, "yes"),
        )

    # Create org instance
    o = Org(
        org_id,
        config_path=config_file,
    )

    g = o.Group(
        org_group_id,
        config_path=config_file,
    )

    assert g.config.name == "NA"
    assert g.config.description == "NA"

    # Test basic properties
    g.config.name = org_group_name
    g.config.description = org_group_description

    assert g.config.name == org_group_name
    assert g.config.description == org_group_description

    assert g.config.options.is_open is False
    g.config.options.is_open = True
    assert g.config.options.is_open is True

    assert g.config.options.allow_inbound_mail is False
    g.config.options.allow_inbound_mail = True
    assert g.config.options.allow_inbound_mail is True

    assert g.config.options.mail_verify_dkim is False
    g.config.options.mail_verify_dkim = True
    assert g.config.options.mail_verify_dkim is True

    assert g.config.options.mail_verify_spf is False
    g.config.options.mail_verify_spf = True
    assert g.config.options.mail_verify_spf is True

    assert g.config.options.show_members is False
    g.config.options.show_members = True
    assert g.config.options.show_members is True

    assert g.config.options.show_description is False
    g.config.options.show_description = True
    assert g.config.options.show_description is True

    assert g.config.options.show_profile is False
    g.config.options.show_profile = True
    assert g.config.options.show_profile is True

    # Verify all operations were performed
    for k, v in gcheck.items():
        assert v is True, f"Operation {k} was not performed"

    assert g._api_root == "https://api.novem.io/v1/"


def test_org_group_config_dict(requests_mock):
    org_id = "test_org"

    org_group_id = "test_org_group"
    org_group_name = "long group test name"
    org_group_description = "long group test description"

    base = os.path.dirname(os.path.abspath(__file__))
    config_file = f"{base}/test.conf"

    config = configparser.ConfigParser()
    config.read(config_file)
    api_root = config["general"]["api_root"]

    gcheck = {
        "create": False,
        "desc": False,
        "name": False,
        "is_open": False,
        "allow_inbound_mail": False,
        "mail_verify_dkim": False,
        "mail_verify_spf": False,
        "show_description": False,
        "show_members": False,
        "show_profile": False,
    }

    cache = {
        "desc": "NA",
        "name": "NA",
        "is_open": "no",
        "allow_inbound_mail": "no",
        "mail_verify_dkim": "no",
        "mail_verify_spf": "no",
        "show_description": "no",
        "show_members": "no",
        "show_profile": "no",
    }

    def verify_write(key, val, request, context):
        gcheck[key] = True
        cache[key] = val
        assert request.text == val
        return ""

    def verify_read(key, val, request, context):
        gcheck[key] = True
        return cache[key]

    def verify_create(request, context):
        gcheck["create"] = True
        return ""

    # Plot creation endpoint
    requests_mock.register_uri(
        "put",
        f"{api_root}admin/orgs/{org_id}",
        text=verify_create,
    )

    requests_mock.register_uri(
        "put",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}",
        text=verify_create,
    )

    # basic config settings
    requests_mock.register_uri(
        "post",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/name",
        text=partial(verify_write, "name", org_group_name),
    )
    requests_mock.register_uri(
        "get",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/name",
        text=partial(verify_read, "name", org_group_name),
    )

    requests_mock.register_uri(
        "post",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/description",
        text=partial(verify_write, "desc", org_group_description),
    )

    requests_mock.register_uri(
        "get",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/description",
        text=partial(verify_read, "desc", org_group_description),
    )

    # basic config options
    for opt in [
        "allow_inbound_mail",
        "mail_verify_dkim",
        "mail_verify_spf",
        "is_open",
        "show_description",
        "show_members",
        "show_profile",
    ]:
        requests_mock.register_uri(
            "post",
            f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/options/{opt}",
            text=partial(verify_write, opt, "yes"),
        )
        requests_mock.register_uri(
            "get",
            f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/profile/options/{opt}",
            text=partial(verify_read, opt, "yes"),
        )

    # Create org instance
    o = Org(
        org_id,
        config_path=config_file,
    )

    g = o.Group(
        org_group_id,
        config_path=config_file,
        config={
            "name": org_group_name,
            "description": org_group_description,
            "options": {
                "is_open": True,
                "show_members": True,
                "show_description": True,
                "show_profile": True,
                "allow_inbound_mail": True,
                "mail_verify_dkim": True,
            },
        },
    )

    assert g.config.name == org_group_name
    assert g.config.description == org_group_description
    assert g.config.options.is_open is True
    assert g.config.options.allow_inbound_mail is True
    assert g.config.options.mail_verify_dkim is True
    assert g.config.options.mail_verify_spf is False
    assert g.config.options.show_members is True
    assert g.config.options.show_description is True
    assert g.config.options.show_profile is True

    # fianl toggle test
    g.config.options.mail_verify_spf = True
    assert g.config.options.mail_verify_spf is True

    # Verify all operations were performed
    for k, v in gcheck.items():
        assert v is True, f"Operation {k} was not performed"

    assert g._api_root == "https://api.novem.io/v1/"


def test_org_group_roles_prop(requests_mock):
    org_id = "test_org"

    org_group_id = "test_org_group"

    base = os.path.dirname(os.path.abspath(__file__))
    config_file = f"{base}/test.conf"

    config = configparser.ConfigParser()
    config.read(config_file)
    api_root = config["general"]["api_root"]

    gcheck = {
        "create": False,
        "members": False,
        "admins": False,
        "superusers": False,
        "founders": False,
    }

    cache = {"desc": "NA", "name": "NA", "members": [], "admins": [], "superusers": [], "founders": []}

    def add_cache(key, request, context):

        # Extract user_id from URL
        path_parts = request.path.split("/")
        user_id = path_parts[-1]  # Get the last part of the URL

        cache[key].append(user_id)
        return ""

    def rem_cache(key, request, context):
        cache[key] = [x for x in cache[key] if x != request.text]
        return ""

    def read_cache(key, request, context):
        res = json.dumps([{"name": k} for k in cache[key]])
        return res

    def delete_resource(key, user_id, request, context):
        # Extract user_id from URL
        path_parts = request.path.split("/")
        user_id = path_parts[-1]  # Get the last part of the URL

        # Remove the user from the specified role list
        if user_id in cache[key]:
            cache[key].remove(user_id)

        return ""

    def verify_read(key, val, request, context):
        gcheck[key] = True
        return cache[key]

    def verify_create(request, context):
        gcheck["create"] = True
        return ""

    # Plot creation endpoint
    requests_mock.register_uri(
        "put",
        f"{api_root}admin/orgs/{org_id}",
        text=verify_create,
    )

    requests_mock.register_uri(
        "put",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}",
        text=verify_create,
    )

    # Define all the roles to be mocked
    roles = ["members", "admins", "superusers", "founders"]

    # Register mocks for all roles
    for role in roles:
        # POST - Add a user to a role
        requests_mock.register_uri(
            "put",
            re.compile(f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/roles/{role}/.*"),
            text=partial(add_cache, role),
        )

        # GET - List all users in a role
        requests_mock.register_uri(
            "get", f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/roles/{role}", text=partial(read_cache, role)
        )

        # DELETE - Remove a specific user from a role
        requests_mock.register_uri(
            "delete",
            re.compile(f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/roles/{role}/.*"),
            text=partial(delete_resource, role, None),
        )

    # Create org instance
    o = Org(
        org_id,
        config_path=config_file,
    )

    g = o.Group(
        org_group_id,
        config_path=config_file,
    )

    assert len(g.roles.members) == 0
    assert len(g.roles.superusers) == 0
    assert len(g.roles.admins) == 0

    g.roles.members = ["user1", "user2"]
    assert list(g.roles.members) == ["user1", "user2"]
    g.roles.members -= "user2"
    assert list(g.roles.members) == ["user1"]
    g.roles.members += "user3"
    assert list(g.roles.members) == ["user1", "user3"]

    g.roles.superusers = ["suser1", "suser2"]
    assert list(g.roles.superusers) == ["suser1", "suser2"]
    g.roles.superusers -= "suser2"
    assert list(g.roles.superusers) == ["suser1"]
    g.roles.superusers += "suser3"
    assert list(g.roles.superusers) == ["suser1", "suser3"]

    g.roles.admins = ["auser1", "auser2"]
    assert list(g.roles.admins) == ["auser1", "auser2"]
    g.roles.admins -= "auser2"
    assert list(g.roles.admins) == ["auser1"]
    g.roles.admins += "auser3"
    assert list(g.roles.admins) == ["auser1", "auser3"]

    g.roles.founders = ["fuser1", "fuser2"]
    assert list(g.roles.founders) == ["fuser1", "fuser2"]
    g.roles.founders -= "fuser2"
    assert list(g.roles.founders) == ["fuser1"]
    g.roles.founders += "fuser3"
    assert list(g.roles.founders) == ["fuser1", "fuser3"]


def test_org_group_roles_dict(requests_mock):
    org_id = "test_org"

    org_group_id = "test_org_group"

    base = os.path.dirname(os.path.abspath(__file__))
    config_file = f"{base}/test.conf"

    config = configparser.ConfigParser()
    config.read(config_file)
    api_root = config["general"]["api_root"]

    gcheck = {
        "create": False,
        "members": False,
        "admins": False,
        "superusers": False,
        "founders": False,
    }

    cache = {"desc": "NA", "name": "NA", "members": [], "admins": [], "superusers": [], "founders": []}

    def add_cache(key, request, context):

        # Extract user_id from URL
        path_parts = request.path.split("/")
        user_id = path_parts[-1]  # Get the last part of the URL

        cache[key].append(user_id)
        return ""

    def rem_cache(key, request, context):
        cache[key] = [x for x in cache[key] if x != request.text]
        return ""

    def read_cache(key, request, context):
        res = json.dumps([{"name": k} for k in cache[key]])
        return res

    def delete_resource(key, user_id, request, context):
        # Extract user_id from URL
        path_parts = request.path.split("/")
        user_id = path_parts[-1]  # Get the last part of the URL

        # Remove the user from the specified role list
        if user_id in cache[key]:
            cache[key].remove(user_id)

        return ""

    def verify_read(key, val, request, context):
        gcheck[key] = True
        return cache[key]

    def verify_create(request, context):
        gcheck["create"] = True
        return ""

    # Plot creation endpoint
    requests_mock.register_uri(
        "put",
        f"{api_root}admin/orgs/{org_id}",
        text=verify_create,
    )

    requests_mock.register_uri(
        "put",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}",
        text=verify_create,
    )

    # Define all the roles to be mocked
    roles = ["members", "admins", "superusers", "founders"]

    # Register mocks for all roles
    for role in roles:
        # POST - Add a user to a role
        requests_mock.register_uri(
            "put",
            re.compile(f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/roles/{role}/.*"),
            text=partial(add_cache, role),
        )

        # GET - List all users in a role
        requests_mock.register_uri(
            "get", f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/roles/{role}", text=partial(read_cache, role)
        )

        # DELETE - Remove a specific user from a role
        requests_mock.register_uri(
            "delete",
            re.compile(f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}/roles/{role}/.*"),
            text=partial(delete_resource, role, None),
        )

    # Create org instance
    o = Org(
        org_id,
        config_path=config_file,
    )

    g = o.Group(
        org_group_id,
        config_path=config_file,
        roles={
            "members": ["user1", "user3"],
            "admins": ["auser1", "auser3"],
            "founders": ["fuser1", "fuser3"],
            "superusers": ["suser1", "suser3"],
        },
    )

    assert list(g.roles.members) == ["user1", "user3"]
    assert list(g.roles.superusers) == ["suser1", "suser3"]
    assert list(g.roles.admins) == ["auser1", "auser3"]
    assert list(g.roles.founders) == ["fuser1", "fuser3"]


def test_org_group_permissions(requests_mock):
    org_id = "test_org"
    org_group_id = "test_org_group"

    base = os.path.dirname(os.path.abspath(__file__))
    config_file = f"{base}/test.conf"

    config = configparser.ConfigParser()
    config.read(config_file)
    api_root = config["general"]["api_root"]

    gcheck = {
        "create": False,
    }

    def verify_create(request, context):
        gcheck["create"] = True
        return ""

    # Plot creation endpoint
    requests_mock.register_uri(
        "put",
        f"{api_root}admin/orgs/{org_id}",
        text=verify_create,
    )

    requests_mock.register_uri(
        "put",
        f"{api_root}admin/orgs/{org_id}/groups/{org_group_id}",
        text=verify_create,
    )

    o = Org(org_id, config_path=config_file, permissions="rxw")
    g = o.Group(org_group_id, config_path=config_file, permissions="rw")

    assert g.permissions == "rw"
    g.permissions = "x"
    assert g.permissions == "x"
    assert g.w("permissions", "rax").permissions == "rax"

    assert g.get_share_string() == f"+{org_id}~{org_group_id}~rax"


def test_group_profile_selects_the_connection(requests_mock):
    """`profile` picks the account to connect as; group settings are `config`."""
    import configparser
    import os

    from novem import Org

    base = os.path.dirname(os.path.abspath(__file__))
    config_file = f"{base}/test.conf"
    conf = configparser.ConfigParser()
    conf.read(config_file)
    api_root = conf["general"]["api_root"]
    token = conf["profile:demo"]["token"]

    written = {}
    requests_mock.register_uri("put", f"{api_root}admin/orgs/test_org", text="")
    requests_mock.register_uri("put", f"{api_root}admin/orgs/test_org/groups/test_group", text="")
    requests_mock.register_uri(
        "post",
        f"{api_root}admin/orgs/test_org/groups/test_group/profile/options/allow_inbound_mail",
        text=lambda request, context: written.setdefault("allow_inbound_mail", request.text) and "",
    )

    org = Org("test_org", profile="demo", config_path=config_file)
    group = org.Group(
        "test_group",
        profile="demo",
        config={"options": {"allow_inbound_mail": True}},
        config_path=config_file,
    )

    assert written == {"allow_inbound_mail": "yes"}
    assert group.token == token
    for request in requests_mock.request_history:
        assert request.headers["Authorization"] == f"Bearer {token}"


def test_group_option_reads_ignore_the_trailing_newline(requests_mock):
    import configparser
    import os

    from novem import Org

    base = os.path.dirname(os.path.abspath(__file__))
    config_file = f"{base}/test.conf"
    conf = configparser.ConfigParser()
    conf.read(config_file)
    api_root = conf["general"]["api_root"]

    root = f"{api_root}admin/orgs/test_org/groups/test_group"
    requests_mock.register_uri("get", f"{root}/profile/options/allow_inbound_mail", text="yes\n")
    requests_mock.register_uri("get", f"{root}/profile/options/mail_verify_spf", text="no\n")

    group = Org("test_org", create=False, config_path=config_file).Group(
        "test_group", create=False, config_path=config_file
    )
    assert group.config.options.allow_inbound_mail is True
    assert group.config.options.mail_verify_spf is False


def test_org_group_role_names_are_percent_encoded(requests_mock):
    base = os.path.dirname(os.path.abspath(__file__))
    config_file = f"{base}/test.conf"
    config = configparser.ConfigParser()
    config.read(config_file)
    api_root = config["general"]["api_root"]

    group = f"{api_root}admin/orgs/o/groups/g"
    requests_mock.register_uri("put", re.compile(f"{api_root}admin/orgs/o.*"), text="")
    requests_mock.register_uri("delete", re.compile(f"{group}/roles/members/.+"), text="")
    current = [{"name": "old#1"}]
    requests_mock.register_uri("get", f"{group}/roles/members", text=lambda r, c: json.dumps(current))

    g = Org("o", config_path=config_file).Group("g", config_path=config_file)

    g.roles.members = ["a/b@example.com", "q?x"]
    g.roles.members -= "old#1"

    sent = [(r.method, r.url) for r in requests_mock.request_history if "/roles/members/" in r.url]
    assert ("DELETE", f"{group}/roles/members/old%231") in sent
    assert ("PUT", f"{group}/roles/members/a%2Fb@example.com") in sent
    assert ("PUT", f"{group}/roles/members/q%3Fx") in sent
