from netlab.roles import BY_CODE, ROLES, catalogue, parse_name, role_for_name


def test_compact_names():
    assert parse_name("ieork01-wr01") == {"site": "ieork01", "code": "wr", "number": "01"}
    assert parse_name("usdal01-as12") == {"site": "usdal01", "code": "as", "number": "12"}
    for bad in ("leaf1", "ieork1-wr01", "ieork01-wr1", "IEORK01-WR01", "ieork01-wr01-x"):
        assert parse_name(bad) is None, bad


def test_role_from_name():
    assert role_for_name("iedub01-cs02").role == "core"
    assert role_for_name("iedub01-ds01").role == "distribution"
    assert role_for_name("ieork01-as01").group == "access_switch"
    assert role_for_name("ieork01-wr01").group == "wan_router"
    assert role_for_name("ieork01-er01").group == "external_router"
    assert role_for_name("ieork01-ef01").role == "external-firewall"
    assert role_for_name("ieork01-if02").role == "internal-firewall"
    assert role_for_name("ieork01-zz01") is None
    assert role_for_name("spine1") is None


def test_catalogue_is_consistent():
    roles = [r.role for r in ROLES]
    assert len(roles) == len(set(roles))
    assert len(BY_CODE) == len([r for r in ROLES if r.code])
    assert {"role", "label", "code", "group", "tier"} <= set(catalogue()[0])


def test_series_codes_are_all_known():
    # branch and campus, then data center
    # the compact codes of the series' naming standard
    assert set(BY_CODE) == {"er", "ef", "wr", "if", "cs", "ds", "as", "sp", "lf", "bl", "sl"}


def test_tiers_go_from_edge_to_access():
    tier = {r.code: r.tier for r in ROLES if r.code}
    assert tier["er"] < tier["ef"] < tier["wr"] < tier["if"] < tier["cs"] < tier["ds"] < tier["as"]


def test_data_center_codes():
    assert role_for_name("iedub02-sp01").role == "spine"
    assert role_for_name("iedub02-lf04").group == "leaf"
    assert role_for_name("iedub02-bl01").role == "border-leaf"
    assert role_for_name("iedub02-sl01").group == "service_leaf"
