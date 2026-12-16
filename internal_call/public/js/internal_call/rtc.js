// One WebRTC call between two browsers. Signalling goes through the Frappe server
// (internal_call.api.send_signal); audio and video go straight between the browsers, or through TURN.

export class CallSession {
	constructor({ iceServers, video, sendSignal, onRemoteStream, onState }) {
		this.iceServers = iceServers || [];
		this.video = !!video;
		this.wantsRemoteVideo = !!video; // stays true when our own camera falls back to voice
		this.sendSignal = sendSignal;
		this.onRemoteStream = onRemoteStream || (() => {});
		this.onState = onState || (() => {});
		this.pc = null;
		this.local = null;
		this.remote = null;
		this.outbox = [];
		this.flushTimer = null;
		this.pendingRemote = [];
		this.closed = false;
		this.muted = false;
		this.cameraOff = false;
	}

	// Ask for the microphone (and camera). Falls back to voice when there is no usable camera.
	async openMedia() {
		if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
			const error = new Error("insecure");
			error.name = "InsecureContext";
			throw error;
		}
		const video = this.video ? { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" } : false;
		try {
			this.local = await navigator.mediaDevices.getUserMedia({ audio: true, video });
		} catch (error) {
			const cameraProblem = ["NotFoundError", "OverconstrainedError", "NotReadableError"].includes(error.name);
			if (!this.video || !cameraProblem) throw error;
			this.video = false;
			this.local = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
		}
		if (this.closed) this.stopTracks();
		return this.local;
	}

	createPeer() {
		if (this.pc) return this.pc;
		const pc = new RTCPeerConnection({ iceServers: this.iceServers });
		this.pc = pc;
		if (this.local) for (const track of this.local.getTracks()) pc.addTrack(track, this.local);
		pc.ontrack = (event) => {
			if (!this.remote) this.remote = event.streams[0] || new MediaStream();
			if (!event.streams[0]) this.remote.addTrack(event.track);
			this.onRemoteStream(this.remote);
		};
		pc.onicecandidate = (event) => {
			if (event.candidate) this.queue(event.candidate.toJSON ? event.candidate.toJSON() : event.candidate);
		};
		pc.onconnectionstatechange = () => this.onState(pc.connectionState);
		// Older Safari has no connectionState: map the ICE state instead.
		pc.oniceconnectionstatechange = () => {
			if (pc.connectionState !== undefined) return;
			const map = { connected: "connected", completed: "connected", disconnected: "disconnected", failed: "failed" };
			if (map[pc.iceConnectionState]) this.onState(map[pc.iceConnectionState]);
		};
		return pc;
	}

	async makeOffer() {
		const pc = this.createPeer();
		// A video call where our camera is missing: still ask to receive the other side's video.
		if (this.wantsRemoteVideo && !this.hasLocalVideo()) pc.addTransceiver("video", { direction: "recvonly" });
		const offer = await pc.createOffer();
		await pc.setLocalDescription(offer);
		this.sendSignal({ type: "offer", sdp: offer.sdp });
	}

	async handle(signal) {
		if (this.closed || !signal) return;
		if (signal.type === "offer") {
			const pc = this.createPeer();
			await pc.setRemoteDescription({ type: "offer", sdp: signal.sdp });
			await this.flushRemoteCandidates();
			const answer = await pc.createAnswer();
			await pc.setLocalDescription(answer);
			this.sendSignal({ type: "answer", sdp: answer.sdp });
		} else if (signal.type === "answer" && this.pc) {
			await this.pc.setRemoteDescription({ type: "answer", sdp: signal.sdp });
			await this.flushRemoteCandidates();
		} else if (signal.type === "candidates") {
			for (const candidate of signal.candidates || []) {
				if (this.pc && this.pc.remoteDescription) {
					await this.pc.addIceCandidate(candidate).catch(() => {});
				} else {
					this.pendingRemote.push(candidate);
				}
			}
		}
	}

	async flushRemoteCandidates() {
		const list = this.pendingRemote;
		this.pendingRemote = [];
		for (const candidate of list) await this.pc.addIceCandidate(candidate).catch(() => {});
	}

	// ICE candidates are sent in small batches: one request every 250 ms instead of one per candidate.
	queue(candidate) {
		this.outbox.push(candidate);
		if (this.flushTimer) return;
		this.flushTimer = setTimeout(() => {
			const candidates = this.outbox;
			this.outbox = [];
			this.flushTimer = null;
			if (!this.closed && candidates.length) this.sendSignal({ type: "candidates", candidates });
		}, 250);
	}

	toggleMute() {
		this.muted = !this.muted;
		for (const track of this.local?.getAudioTracks() || []) track.enabled = !this.muted;
		return this.muted;
	}

	toggleCamera() {
		this.cameraOff = !this.cameraOff;
		for (const track of this.local?.getVideoTracks() || []) track.enabled = !this.cameraOff;
		return this.cameraOff;
	}

	hasLocalVideo() {
		return !!this.local && this.local.getVideoTracks().length > 0;
	}

	stopTracks() {
		for (const track of this.local?.getTracks() || []) track.stop();
	}

	close() {
		this.closed = true;
		clearTimeout(this.flushTimer);
		this.stopTracks();
		if (this.pc) {
			this.pc.ontrack = this.pc.onicecandidate = this.pc.onconnectionstatechange = null;
			this.pc.oniceconnectionstatechange = null;
			try {
				this.pc.close();
			} catch (e) {
				// already closed
			}
		}
		this.pc = null;
	}
}
