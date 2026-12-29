#!/usr/bin/env python3
"""Khione Test Lab: every edition in its own virtual machine.

  tools/test-lab.py                    open the window
  tools/test-lab.py all [edition...]   build, install and test everything, or just these
  tools/test-lab.py build <edition>    build its ISO and install it (or an older one: build node 3.4.1)
  tools/test-lab.py test <edition>     run the feature tests on a fresh copy
  tools/test-lab.py update <edition>   the same after updating it: for when an older one is installed
  tools/test-lab.py disks [way...]     install a Node in every way the installer can, and reinstall it with its files
                                       kept: whole, encrypted, by-hand, text
  tools/test-lab.py keep <edition>     reinstall a copy of the installed one, with its files kept
  tools/test-lab.py open <edition>     use it (sign in as tester, password khione)
  tools/test-lab.py fresh <edition>    the same, from the very first start
  tools/test-lab.py installer <edition>  go through its installer yourself
  tools/test-lab.py run <edition> 'ls'   run a command as root in the open one
  tools/test-lab.py remove             delete the machines, the ISOs and the menu entry

Nothing here needs your password, and nothing on this computer is changed.
"""
import sys

from testlab import commands

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.exit(commands.main(sys.argv[1:], __doc__))
