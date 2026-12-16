// Ring and ring-back tones made with WebAudio, so there is no sound file to load.
// Browsers allow sound only after the user has clicked the page: unlock() runs on the first click.

export class Ringtone {
	constructor() {
		this.ctx = null;
		this.timer = null;
		this.nodes = [];
	}

	unlock() {
		const AudioCtx = window.AudioContext || window.webkitAudioContext;
		if (!this.ctx && AudioCtx) {
			try {
				this.ctx = new AudioCtx();
			} catch (e) {
				this.ctx = null;
			}
		}
		if (this.ctx && this.ctx.state === "suspended") this.ctx.resume().catch(() => {});
	}

	start(kind) {
		this.stop();
		this.unlock();
		if (!this.ctx) return;
		// incoming: two short bursts every 2.5 s; ringback (caller hears it): one long tone every 4 s.
		const pattern =
			kind === "incoming"
				? { freqs: [440, 480], bursts: [[0, 0.4], [0.6, 0.4]], period: 2.5, volume: 0.14 }
				: { freqs: [425], bursts: [[0, 1.0]], period: 4, volume: 0.05 };
		const play = () => this.playBursts(pattern);
		play();
		this.timer = setInterval(play, pattern.period * 1000);
	}

	playBursts({ freqs, bursts, volume }) {
		const ctx = this.ctx;
		if (!ctx) return;
		const now = ctx.currentTime;
		for (const [offset, length] of bursts) {
			const gain = ctx.createGain();
			gain.gain.setValueAtTime(0, now + offset);
			gain.gain.linearRampToValueAtTime(volume, now + offset + 0.02);
			gain.gain.setValueAtTime(volume, now + offset + length - 0.03);
			gain.gain.linearRampToValueAtTime(0, now + offset + length);
			gain.connect(ctx.destination);
			for (const freq of freqs) {
				const osc = ctx.createOscillator();
				osc.type = "sine";
				osc.frequency.value = freq;
				osc.connect(gain);
				osc.start(now + offset);
				osc.stop(now + offset + length + 0.05);
				this.nodes.push(osc);
				osc.onended = () => {
					this.nodes = this.nodes.filter((n) => n !== osc);
				};
			}
		}
	}

	stop() {
		clearInterval(this.timer);
		this.timer = null;
		for (const node of this.nodes) {
			try {
				node.stop();
			} catch (e) {
				// already stopped
			}
		}
		this.nodes = [];
	}
}
