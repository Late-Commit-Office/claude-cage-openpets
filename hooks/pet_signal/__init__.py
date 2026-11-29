"""The pet hook's modules. hooks/pet-signal.py is the script Claude Code runs.

  store     per-session state file and the lock that makes hook runs take turns
  pet       calls to the pet (OpenPets through the computer MCP endpoint),
            loops and delayed animation steps
  bubbles   bubble text, titles and the Open Cage button
  reply     finding a question at the end of Claude's reply
  handlers  what each hook event does
"""
