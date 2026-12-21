from pathlib import Path

from pyaml_test_lattice import lattices

from pyaml.accelerator import Accelerator

lattice_name = "fodo_1gev_6d.json"

if not Path(lattice_name).exists():
    print(f"Copying {lattice_name} from pyaml-test-lattice.")
    with open(lattices[lattice_name], "r") as fin:
        with open(lattice_name, "w") as fout:
            for line in fin:
                fout.write(line)

sr = Accelerator.load("conf.yaml")

orm = sr.design.tool.orm
orm.measure()

print(orm.latest_measurement["matrix"])
