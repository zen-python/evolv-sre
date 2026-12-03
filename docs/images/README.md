# Screenshots

`tui.png` is referenced by [docs/cli.md](../cli.md). To produce it:

```bash
MEMORY=5g deploy/minikube/profile.sh
esre bootstrap --context agent-lab --apply --confirm
esre tui --context agent-lab
# then type: /chaos apply   and   /diagnose agent-chaos-05
```

Capture the terminal (e.g. `gnome-screenshot -a`, `flameshot gui`, or the terminal's own export)
and save it as `docs/images/tui.png`, 1600px wide or more.
