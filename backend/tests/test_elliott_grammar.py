import pytest

from app.indicators.elliott_grammar import geometry, validate_pattern, valid_children


@pytest.mark.parametrize("prices,valid",[
    ([100,120,109,144,130,150],True),
    ([100,120,110,132,121,151],False),
    ([100,120,110,133,121,151],True),
    ([200,180,190,156,170,150],True),
])
def test_percent_wave3(prices,valid):
    assert (geometry("I",prices)["status"]!="invalid") is valid


def test_intrawave_extremes_are_hard_rules():
    p=[100,120,109,144,130,150]
    assert geometry("I",p,extrema=[(100,120),(100,120),(109,144),(130,144),(130,150)])["status"]=="invalid"
    assert geometry("I",p,extrema=[(100,120),(109,120),(109,144),(120,144),(130,150)])["status"]=="invalid"


@pytest.mark.parametrize("kind,prices,children,role,subtype",[
    ("L",[100,130,109,136,120,140],["Z"]*5,"I.1","contracting"),
    ("E",[100,130,109,136,120,140],["Z"]*5,"I.5","contracting"),
    ("L",[100,120,110,140,115,166],["Z"]*5,"I.1","expanding"),
    ("Z",[100,80,92,71],["I","Z","I"],"I.2","regular"),
    ("F",[100,80,98,78],["Z","Z","I"],"I.4","regular"),
    ("F",[100,80,103,75],["Z","Z","I"],"I.4","expanded"),
    ("T",[100,84,97,88,94,90],["Z"]*5,"I.4","contracting"),
    ("T",[100,84,97,88,97,91],["Z"]*5,"I.4","barrier"),
    ("T",[100,91,99,89,101,87],["Z"]*5,"I.4","expanding"),
    ("MZ",[100,80,89,72],["Z","Z","Z"],"I.2","double"),
    ("CMB",[100,80,91,84],["F","Z","T"],"I.2","double"),
])
def test_source_fixture(kind,prices,children,role,subtype):
    result=validate_pattern(kind,prices,children,role)
    assert result["status"]=="confirmed"
    assert result["subtype"]==subtype


def test_parent_role_and_compound_restrictions():
    p=[100,130,109,136,120,140]
    assert validate_pattern("L",p,["Z"]*5,"I.3")["status"]=="invalid"
    assert not valid_children("L",["I","Z","Z","Z","I"])
    assert not valid_children("MZ",["Z","T","Z","Z","Z"])
    assert valid_children("MZ",["Z","Z","Z","T","Z"])
    assert not valid_children("CMB",["Z","F","Z"])
    assert valid_children("T",["Z","Z","MZ","Z","Z"])
    assert not valid_children("T",["T","Z","Z","Z","Z"])
    assert validate_pattern("I",[100,120,109,144,130,150],None)["status"]=="insufficient"
