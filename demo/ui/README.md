# Praxis routing demo console

[Watch the routing demo (MP4)](../../docs/media/praxis-model-routing.mp4) · [English captions](../../docs/media/praxis-model-routing.vtt) · [Poster](../../docs/media/praxis-model-routing-poster.png)

The recording captures two live requests through the same Praxis endpoint on OpenShift. Qwen 2.5 3B answered the simple prompt on CPU, and IBM Granite 3.1 8B answered the complex prompt on an Intel accelerator. Both requests returned HTTP 200. The running workload resource limits confirmed the pool assignments.

The console runs on loopback and uses the existing Praxis and classifier services through OpenShift port-forwards. It needs no MaaS key of its own. Praxis applies the existing MaaS configuration.

In separate terminals, with the authorized lab context selected:

```sh
oc -n agma-spike port-forward svc/praxis-single 18080:8080
oc -n agma-spike port-forward svc/classify-shim 18081:8081
python3 server.py
```

Open http://127.0.0.1:8765. Run the simple and complex presets. Verify HTTP 200, the selected model header and the answering model on each run. The CPU and Intel accelerator labels follow the lab's documented model-to-pool mapping. The console shows a separate call to the same classifier for the label and scores.

See the [Praxis demo record](../README.md) for the measured cluster behavior.
