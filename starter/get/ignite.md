# Get Apache Ignite

Start in the [Codewalk checkout](codewalk.md). Bootstrap fetches Apache Ignite **2.17.0**, commit `d53d4540b64bb4a25f1a5a1003c4338727628c9f`, and verifies its pinned source tree. It puts the source in `demo/ignite-2.17.0/`. A verified tree is reused on later runs. GitHub's pinned archive is the fallback when Git cannot fetch the commit.

~~~sh
python3 bootstrap.py demo ignite
python3 codewalk.py validate --script walks/ignite-thin-client/ignite-thin-client.walk.json
~~~

The walk is **Apache Ignite 2.17.0: the thin client, from the API to the cache and back**.

To follow it in IDEA, open the Codewalk checkout itself as the project. In the Codewalk panel choose **Apache Ignite 2.17.0: the thin client…**, then click **Start** and **Play**. The walk's code root is `demo/ignite-2.17.0/`, so the editor follows the narration into that folder. For the browser player instead, run `python3 bootstrap.py run ignite`. A player started that way with `--no-open` can be joined from IDEA with **Attach to a Running Player…** in the panel's title actions; stop it in its terminal with Ctrl+C.

In the starter test, Git transferred 28,801,883 bytes of objects in 32.56 seconds. The full bootstrap took 658 seconds on a Windows drive from WSL, including checkout, verification and making the source read-only. The installed tree and its Git data occupied about 148 MB.
