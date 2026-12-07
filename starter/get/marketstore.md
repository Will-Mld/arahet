# Get MarketStore

Start in the [Codewalk checkout](codewalk.md). Bootstrap fetches MarketStore **v4.1.23**, commit `007586568aa92a1c83189b3c06843dc27a23e5b3`, and verifies it against the Go checksum database's module checksum. The original repository is gone. Bootstrap tries public Git copies and can use the Go module mirror. It puts the verified source in `demo/marketstore-v4.1.23/` and reuses it on later runs.

~~~sh
python3 bootstrap.py demo marketstore
python3 codewalk.py validate --script walks/marketstore/marketstore.walk.json
python3 codewalk.py validate --script walks/marketstore-demo/demo.walk.json
~~~

To follow it in IDEA, open the Codewalk checkout itself as the project. In the Codewalk panel choose **Alpaca MarketStore v4.1.23: code walk with its schemas** for the full walk or **MarketStore in five minutes** for the short one, then click **Start** and **Play**. Both walks' code root is `demo/marketstore-v4.1.23/`, so the editor follows the narration into that folder. For the browser player instead, run `python3 bootstrap.py run marketstore` or `python3 bootstrap.py run demo`. A player started with `--no-open` can be joined from IDEA with **Attach to a Running Player…** in the panel's title actions; stop it in its terminal with Ctrl+C.

In the starter test, Git transferred 724,448 bytes of objects in 1.66 seconds. The verified download and checkout took 10 seconds in total. The installed tree and its Git data occupied about 4 MB.
