import json
from pathlib import Path

import pytest

from pyaml import PyAMLConfigException
from pyaml.accelerator import Accelerator
from pyaml.configuration import ConfigurationManager
from pyaml.configuration.restfetcher import fetch_remote_config


def test_configuration_manager_add_from_dict(
    simulator_fragment_factory,
    ebs_lattice_file,
):
    manager = ConfigurationManager()

    result = manager.add(
        {
            "facility": "Dict Facility",
            "machine": "dict_ring",
            "energy": 3.0e9,
            "data_folder": "data",
            "simulators": [simulator_fragment_factory("design")],
            "devices": [],
        },
        source_name="dict-fixture",
    )

    assert result is None
    assert manager.categories() == ["simulators"]
    assert manager.keys() == ["design"]
    assert manager.keys("simulators") == ["design"]
    assert manager.has("simulators", "design")
    assert manager.find("des*") == ["design"]
    assert manager.get("simulators", "design")["lattice"] == str(ebs_lattice_file)


def test_configuration_manager_add_from_yaml_and_json(
    config_manager_base_config,
    config_manager_simulator_json,
):
    manager = ConfigurationManager()

    manager.add(config_manager_base_config)
    manager.add(config_manager_simulator_json)

    assert manager.categories() == ["simulators"]
    assert manager.keys("simulators") == ["design", "analysis"]
    assert Path(manager.get("simulators", "design")["lattice"]).is_absolute()
    assert manager.get("simulators", "analysis")["description"] == "Secondary simulation mode"


def test_configuration_manager_remove_named_entry(
    config_manager_base_config,
    simulator_fragment_factory,
):
    manager = ConfigurationManager()
    manager.add(config_manager_base_config)
    manager.add({"simulators": [simulator_fragment_factory("tracking")]})

    result = manager.remove("simulators", "tracking")

    assert result is None
    assert manager.keys("simulators") == ["design"]
    assert not manager.has("simulators", "tracking")


def test_configuration_manager_replace_named_entry(
    config_manager_base_config,
    ebs_lattice_file,
):
    manager = ConfigurationManager()
    manager.add(config_manager_base_config)

    result = manager.replace(
        "simulators",
        {
            "type": "pyaml.lattice.simulator",
            "name": "design",
            "lattice": str(ebs_lattice_file),
            "description": "Replaced simulator",
        },
    )

    assert result is None
    assert manager.get("simulators", "design")["description"] == "Replaced simulator"


def test_configuration_manager_clear_category_and_settings(
    config_manager_base_config,
    simulator_fragment_factory,
):
    manager = ConfigurationManager()
    manager.add(config_manager_base_config)
    manager.add({"simulators": [simulator_fragment_factory("tracking")]})

    result = manager.clear("simulators")

    assert result is None
    assert manager.keys("simulators") == []
    assert manager.categories() == []
    assert manager.settings()["facility"] == "Test Facility"

    result = manager.clear()

    assert result is None
    assert manager.to_dict() == {"class_path": "pyaml.accelerator.Accelerator"}


def test_configuration_manager_settings_follow_accelerator_config_model_order():
    manager = ConfigurationManager()
    manager.add(
        {
            "facility": "Test Facility",
            "machine": "ring",
            "energy": 3.0e9,
            "alphac": 1.0e-4,
            "data_folder": "data",
            "description": "Ordered settings",
            "devices": [],
        }
    )

    assert list(manager.settings()) == [
        "class_path",
        "facility",
        "machine",
        "energy",
        "alphac",
        "data_folder",
        "description",
    ]


def test_configuration_manager_to_dict_snapshot_can_be_reloaded(
    config_manager_base_config,
    simulator_fragment_factory,
):
    manager = ConfigurationManager()
    manager.add(config_manager_base_config)
    manager.add({"simulators": [simulator_fragment_factory("tracking")]})

    snapshot = manager.to_dict()

    reloaded = ConfigurationManager()
    reloaded.add(snapshot)

    assert reloaded.to_dict() == snapshot


def test_configuration_manager_build_explicitly(
    config_manager_base_config,
    simulator_fragment_factory,
):
    manager = ConfigurationManager()
    manager.add(config_manager_base_config)
    manager.add({"simulators": [simulator_fragment_factory("tracking")]})

    accelerator = manager.build()

    assert isinstance(accelerator, Accelerator)
    assert accelerator.design.name() == "design"
    assert accelerator.simulators()["tracking"].name() == "tracking"


def test_configuration_manager_accumulates_multiple_device_fragments(
    sr_base_fragment,
    sr_devices_fragment,
    tune_monitor_devices_fragment,
):
    manager = ConfigurationManager()
    manager.add(sr_base_fragment)
    manager.add(sr_devices_fragment)
    manager.add(tune_monitor_devices_fragment)

    assert manager.categories() == ["controls", "simulators", "devices"]
    assert manager.keys("devices") == [
        "QF1A-C01",
        "SH1A-C01",
        "SH1A-C02",
        "BPM_C04-01",
        "BPM_C04-02",
        "BETATRON_TUNE",
    ]
    assert manager.has("devices", "QF1A-C01")
    assert manager.has("devices", "SH1A-C01")
    assert manager.has("devices", "SH1A-C02")
    assert manager.has("devices", "BPM_C04-01")
    assert manager.has("devices", "BPM_C04-02")
    assert manager.has("devices", "BETATRON_TUNE")
    assert manager.get("devices", "QF1A-C01")["class_path"] == "pyaml.magnet.quadrupole.Quadrupole"
    assert manager.get("devices", "SH1A-C01")["class_path"] == "pyaml.magnet.cfm_magnet.CombinedFunctionMagnet"
    assert manager.get("devices", "BPM_C04-01")["class_path"] == "pyaml.diagnostics.bpm.BPM"
    assert manager.get("devices", "BETATRON_TUNE")["class_path"] == "pyaml.diagnostics.tune_monitor.BetatronTuneMonitor"


def test_accelerator_load_stays_compatible(config_manager_base_config):
    accelerator = Accelerator.load(config_manager_base_config)

    assert isinstance(accelerator, Accelerator)
    assert accelerator.design.name() == "design"
    assert accelerator.get_description() == "Base configuration for ConfigurationManager tests"


def test_configuration_manager_rejects_duplicate_names(
    config_manager_base_config,
    simulator_fragment_factory,
):
    manager = ConfigurationManager()
    manager.add(config_manager_base_config)

    with pytest.raises(PyAMLConfigException, match="already exists in category 'simulators'"):
        manager.add({"simulators": [simulator_fragment_factory("design")]})


@pytest.mark.parametrize("expression", ["$include(fragments/simulators.json)", "$include( fragments/simulators.json )"])
def test_configuration_manager_adds_remote_source_with_relative_includes(http_config_server, expression):
    manager = ConfigurationManager()
    routes = {
        "/configs/base.yaml": """
type: pyaml.accelerator
facility: Remote Facility
machine: remote_ring
energy: 3000000000.0
data_folder: remote-data
description: Loaded over HTTP
simulators: $include(fragments/simulators.json)
devices: []
""",
        "/configs/fragments/simulators.json": """
[
  {
    "type": "pyaml.lattice.simulator",
    "name": "design",
    "lattice": "../lattices/ebs.mat"
  }
]
""",
    }
    routes["/configs/base.yaml"] = routes["/configs/base.yaml"].replace("$include(fragments/simulators.json)", expression)

    with http_config_server(routes) as base_url:
        manager.add(f"{base_url}/configs/base.yaml")

        assert manager.settings()["facility"] == "Remote Facility"
        assert manager.keys("simulators") == ["design"]
        assert manager.get("simulators", "design")["lattice"] == f"{base_url}/configs/lattices/ebs.mat"


@pytest.mark.parametrize("include_locations", [False, True])
@pytest.mark.parametrize("syntax", ["$include(%s)", "$include( %s )"])
def test_remote_includes_expand_nested_lists_and_mappings(http_config_server, syntax, include_locations):
    routes = {
        "/configs/base.json": json.dumps(
            {"values": ["start", syntax % "fragments/items.yaml", ["nested"], "end"], "child": syntax % "fragments/child.json"}
        ),
        "/configs/fragments/items.yaml": f"- one\n- {syntax % 'more.yaml'}\n",
        "/configs/fragments/more.yaml": "- two\n",
        "/configs/fragments/child.json": '{"answer": 42}',
    }

    with http_config_server(routes) as base_url:
        result, _ = fetch_remote_config(f"{base_url}/configs/base.json", include_locations=include_locations)

    assert result["values"] == ["start", "one", "two", ["nested"], "end"]
    assert result["child"]["answer"] == 42


@pytest.mark.parametrize("expression", ["$path(data/lattice.mat)", "$path( data/lattice.mat )"])
def test_remote_path_resolver_handles_mappings_and_lists(http_config_server, expression):
    routes = {"/configs/base.json": json.dumps({"lattice": expression, "files": [expression]})}

    with http_config_server(routes) as base_url:
        result, _ = fetch_remote_config(f"{base_url}/configs/base.json")

    assert result["lattice"] == f"{base_url}/configs/data/lattice.mat"
    assert result["files"] == [f"{base_url}/configs/data/lattice.mat"]


def test_remote_function_include_detects_cycles(http_config_server):
    routes = {"/a.yaml": "child: $include( b.yaml )\n", "/b.yaml": "child: $include( a.yaml )\n"}

    with http_config_server(routes) as base_url:
        with pytest.raises(PyAMLConfigException, match="Circular remote configuration inclusion"):
            fetch_remote_config(f"{base_url}/a.yaml")


def test_configuration_manager_reports_remote_fetch_failures(http_config_server):
    manager = ConfigurationManager()

    with http_config_server({}) as base_url:
        with pytest.raises(PyAMLConfigException, match="Unable to fetch remote configuration"):
            manager.add(f"{base_url}/missing.yaml")


def test_configuration_manager_repr_is_yellow_pages_like(
    sr_base_fragment,
    sr_arrays_fragment,
    sr_devices_fragment,
):
    manager = ConfigurationManager()
    manager.add(sr_base_fragment)
    manager.add(sr_arrays_fragment)
    manager.add(sr_devices_fragment)

    output = repr(manager)

    assert str(manager) == output
    assert "Settings:" in output
    assert "Controls:" in output
    assert "Simulators:" in output
    assert "Arrays:" in output
    assert "Devices:" in output
    assert "live (tango.pyaml.controlsystem.TangoControlSystem) source=config_manager_sr_base.yaml" in output
    assert "design (pyaml.lattice.simulator.Simulator) source=config_manager_sr_base.yaml" in output
    assert "HCORR (pyaml.arrays.magnet.Magnet) patterns=1 source=config_manager_sr_arrays.yaml" in output
    assert "BPM_C04-01 (pyaml.diagnostics.bpm.BPM) source=config_manager_sr_devices.yaml" in output
    assert "    ." in output


def test_configuration_manager_yellow_pages_like_shortcuts(
    sr_base_fragment,
    sr_arrays_fragment,
    sr_devices_fragment,
):
    manager = ConfigurationManager()
    manager.add(sr_base_fragment)
    manager.add(sr_arrays_fragment)
    manager.add(sr_devices_fragment)

    assert manager["BPM_C04*"] == ["BPM_C04-01", "BPM_C04-02"]
    assert manager.HCORR["class_path"] == "pyaml.arrays.magnet.Magnet"
    assert manager.simulators == ["design"]
