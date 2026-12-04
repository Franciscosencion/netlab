Configurations rendered by the Network Infrastructure Design series' own Ansible example
(automation/templates/eos/*.j2, with platforms/eos.yml and lab/ceos-lab.yml) for Cork.
test_branch.py checks that netlab's branch intent produces the same lines, so a branch
deployed from netlab's intent and one configured with the series' playbooks are identical.
Regenerate them from the series repository whenever its templates or Cork's data change.
