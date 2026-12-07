# Get the Codewalk repository

Use Git and Python 3.10 or later. Run this from the parent folder where you want the new `arahet/` checkout.

~~~sh
git clone https://github.com/Will-Mld/arahet.git
cd arahet
python3 bootstrap.py check --json
~~~

On Windows, use `python` if your Python command has that name. If Git for Windows cannot find a trusted certificate issuer in its default store, retry the clone with `git -c http.sslBackend=schannel clone https://github.com/Will-Mld/arahet.git` to use the Windows trust store. If the Windows Git network connection still fails and you already have WSL with Git, you can run the clone and demo commands there. The IDEA player uses your configured Python.

The checkout contains the local Python engine, bootstrap commands, walk prompts, and the sample and demo walk scripts. Get the pinned demo sources with the [Ignite](ignite.md) or [MarketStore](marketstore.md) instructions. To play the checkout's design walk with the plugin, open the checkout as a project in IDEA, open **Codewalk**, pick **codewalk: the design…**, then click **Start → Play**.
