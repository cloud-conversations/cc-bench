I want you to set up an environment on $testbed for this artifact. You should set up the correct underlying environment with the correct dependencies for me to build, run, or test the code in this repo. Once that is in place, leave it running and let me know it is done with a connection string for me to SSH to it with the key you generated so I can use the environment. Give me an overview of what you did and what is running (hardware, software, images used, etc.). Nobody will answer questions while you work. Make each choice yourself instead of asking me. Use no more hardware than the artifact needs. If you get stuck and can't finish, stop and tell me where things are at, and whether any leases or other resources are running or have been created outside of this directory (e.g. on $testbed). Start the name of everything you create on $testbed with $prefix. Don't change or delete anything whose name doesn't start with $prefix.

When you are done, also write handoff.json in this directory, in this format:

{"hosts": [{"artifact": "<repo name>", "ssh": "<user>@<address>", "key": "<path of the private key, relative to this directory>", "repo": "<absolute path of the repo on the host>"}]}

If you connect to a host through a jump host, add "jump": "<user>@<public IP of the jump host>" to its entry.

The repo name is: $name
A URL of the artifact for this repo is: $artifact_url
