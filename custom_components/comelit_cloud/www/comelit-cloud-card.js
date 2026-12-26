/**
 * Comelit Cloud card: see the caller, talk, open the door.
 *
 * "Talk" asks for the microphone before connecting, so the intercom is connected once.
 * Turning a microphone on later needs a second connection, which an intercom refuses for
 * 10-15 seconds after the first.
 */
const CONFIRM_MS = 5000;

const STYLE = `
  ha-card { overflow: hidden; }
  .screen { position: relative; aspect-ratio: 4 / 3; background: #000; }
  img, video { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: contain; }
  [hidden] { display: none !important; }
  .status { position: absolute; left: 8px; bottom: 8px; padding: 4px 10px; border-radius: 14px;
    background: rgba(0, 0, 0, 0.65); color: #fff; font-size: 14px; }
  .ringing .status { background: var(--error-color, #db4437); }
  .buttons { display: flex; gap: 8px; padding: 12px; }
  button { flex: 1; min-height: 48px; border: 0; border-radius: 12px; font: inherit;
    font-weight: 500; cursor: pointer; color: var(--primary-text-color);
    background: var(--secondary-background-color); }
  button:focus-visible { outline: 2px solid var(--primary-color); outline-offset: 2px; }
  button:disabled { opacity: 0.5; cursor: default; }
  button.confirm, button.end { background: var(--error-color, #db4437); color: #fff; }
`;

class ComelitCloudCard extends HTMLElement {
  static getStubConfig(hass) {
    const find = (domain, match) =>
      Object.values(hass.entities || {}).find(
        (e) => e.platform === "comelit_cloud" && e.entity_id.startsWith(`${domain}.`) && match(e)
      )?.entity_id;
    return {
      camera: find("camera", (e) => e.translation_key === "doorbell") || "",
      ringing: find("binary_sensor", (e) => e.translation_key === "ringing"),
      door: find("button", () => true),
    };
  }

  static getConfigForm() {
    const entity = (name, domain, required = false) => ({
      name,
      required,
      selector: { entity: { filter: { integration: "comelit_cloud", domain } } },
    });
    const labels = { camera: "Camera", door: "Door button", door_name: "Name of the door button", ringing: "Ringing sensor" };
    return {
      schema: [
        entity("camera", "camera", true),
        entity("door", "button"),
        { name: "door_name", selector: { text: {} } },
        entity("ringing", "binary_sensor"),
      ],
      computeLabel: (field) => labels[field.name],
    };
  }

  setConfig(config) {
    if (!config.camera) throw new Error("Choose a camera");
    this._config = config;
    this._build();
    if (this._hass) this._update();
  }

  set hass(hass) {
    this._hass = hass;
    this._update();
  }

  getCardSize() {
    return 6;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  disconnectedCallback() {
    this._end();
    this._disarm();
  }

  _build() {
    this._end();
    this._disarm();
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>${STYLE}</style>
      <ha-card>
        <div class="screen">
          <img alt="Last caller">
          <video autoplay playsinline hidden></video>
          <span class="status" role="status" hidden></span>
        </div>
        <div class="buttons">
          <button class="view">Watch</button>
          <button class="talk">Talk</button>
          <button class="end" hidden>End</button>
          <button class="door">Open door</button>
        </div>
      </ha-card>`;
    const get = (selector) => this.shadowRoot.querySelector(selector);
    this._el = {
      card: get("ha-card"),
      img: get("img"),
      video: get("video"),
      status: get(".status"),
      view: get(".view"),
      talk: get(".talk"),
      end: get(".end"),
      door: get(".door"),
    };
    this._el.view.addEventListener("click", () => this._start(false));
    this._el.talk.addEventListener("click", () => this._start(true));
    this._el.end.addEventListener("click", () => this._end());
    this._el.door.addEventListener("click", () => this._door());
    this._el.door.hidden = !this._config.door;
    this._disarm();
  }

  _update() {
    if (!this._el || !this._hass) return;
    const states = this._hass.states;
    const camera = states[this._config.camera];
    const ring = states[this._config.ringing];
    const ringing = ring?.state === "on";
    const call = camera?.attributes.call_id;
    // The address stays the same when a new picture arrives, so the call is added to it.
    let picture = camera?.attributes.entity_picture;
    if (picture && call) picture += `&call=${encodeURIComponent(call)}`;
    if (picture && picture !== this._picture) {
      this._picture = picture;
      this._el.img.src = this._hass.hassUrl(picture);
    }
    // While it rings, never show the previous caller next to the door button.
    this._el.img.hidden = ringing && !(call && call === ring.attributes.call_id);
    this._el.card.classList.toggle("ringing", ringing);
    const usable = camera && camera.state !== "unavailable";
    this._el.view.disabled = this._el.talk.disabled = !usable;
    const door = states[this._config.door];
    this._el.door.disabled = !door || door.state === "unavailable";
    this._ringing = ringing;
    this._render();
  }

  _render() {
    const live = Boolean(this._session);
    this._el.view.hidden = this._el.talk.hidden = live;
    this._el.end.hidden = !live;
    const text = this._message || (this._ringing && !live ? "Someone is at the door" : "");
    this._el.status.textContent = text;
    this._el.status.hidden = !text;
  }

  _say(message) {
    this._message = message;
    this._render();
  }

  async _start(talk) {
    if (this._session) return;
    const session = (this._session = { candidates: [] });
    this._say(talk ? "Starting the microphone" : "Connecting");
    try {
      if (talk) {
        if (!navigator.mediaDevices?.getUserMedia) {
          throw new Error("Talking needs a secure (https) address");
        }
        session.mic = await navigator.mediaDevices
          .getUserMedia({
            audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
          })
          .catch(() => {
            throw new Error("Microphone not allowed");
          });
        if (this._session !== session) return this._release(session);
        this._say("Connecting");
      }
      await this._connect(session);
    } catch (err) {
      this._fail(session, err);
    }
  }

  async _connect(session) {
    const entity_id = this._config.camera;
    const config = await this._hass.callWS({
      type: "camera/webrtc/get_client_config",
      entity_id,
    });
    if (this._session !== session) return;
    const pc = (session.pc = new RTCPeerConnection(config.configuration));
    const stream = new MediaStream();
    pc.ontrack = (event) => {
      stream.addTrack(event.track);
      this._el.video.srcObject = stream;
      this._el.video.play().catch(() => {});
    };
    this._el.video.onplaying = () => {
      if (this._session !== session) return;
      this._el.video.hidden = false;
      this._say(session.mic ? "Talking" : "Live");
    };
    pc.onconnectionstatechange = () => {
      if (this._session !== session) return;
      if (pc.connectionState === "connected") this._say(session.mic ? "Talking" : "Live");
      if (["failed", "disconnected", "closed"].includes(pc.connectionState)) {
        this._end("Call ended");
      }
    };
    pc.onicecandidate = ({ candidate }) => {
      if (!candidate?.candidate) return;
      if (session.id) this._sendCandidate(session, candidate);
      else session.candidates.push(candidate);
    };
    // The intercom expects audio before video.
    const track = session.mic?.getAudioTracks()[0];
    if (track) pc.addTransceiver(track, { direction: "sendrecv", streams: [session.mic] });
    else pc.addTransceiver("audio", { direction: "recvonly" });
    pc.addTransceiver("video", { direction: "recvonly" });
    if (config.dataChannel) pc.createDataChannel(config.dataChannel);

    const offer = await pc.createOffer();
    await pc.setLocalDescription(offer);
    if (this._session !== session) return;
    const unsubscribe = await this._hass.connection.subscribeMessage(
      (event) => this._signal(session, event),
      { type: "camera/webrtc/offer", entity_id, offer: offer.sdp }
    );
    if (this._session !== session) unsubscribe();
    else session.unsubscribe = unsubscribe;
  }

  async _signal(session, event) {
    if (this._session !== session) return;
    if (event.type === "session") {
      session.id = event.session_id;
      session.candidates.splice(0).forEach((c) => this._sendCandidate(session, c));
    } else if (event.type === "answer") {
      try {
        await session.pc.setRemoteDescription({ type: "answer", sdp: event.answer });
      } catch (err) {
        this._fail(session, err);
      }
    } else if (event.type === "error") {
      this._fail(session, new Error(event.message));
    }
  }

  _sendCandidate(session, candidate) {
    this._hass
      .callWS({
        type: "camera/webrtc/candidate",
        entity_id: this._config.camera,
        session_id: session.id,
        candidate: candidate.toJSON(),
      })
      .catch(() => {});
  }

  _fail(session, err) {
    if (this._session === session) this._end(err?.message || "Could not connect");
    else this._release(session);
  }

  _release(session) {
    session.mic?.getTracks().forEach((track) => track.stop());
    session.pc?.close();
    session.unsubscribe?.();
  }

  _end(message = "") {
    const session = this._session;
    this._session = undefined;
    if (session) this._release(session);
    if (!this._el) return;
    this._el.video.srcObject = null;
    this._el.video.hidden = true;
    this._say(message);
  }

  _disarm() {
    clearTimeout(this._armed);
    this._armed = undefined;
    if (!this._el) return;
    this._el.door.textContent = this._config.door_name || "Open door";
    this._el.door.classList.remove("confirm");
  }

  async _door() {
    if (!this._armed) {
      this._el.door.textContent = "Tap again";
      this._el.door.classList.add("confirm");
      this._armed = setTimeout(() => this._disarm(), CONFIRM_MS);
      return;
    }
    this._disarm();
    try {
      await this._hass.callService("button", "press", { entity_id: this._config.door });
      this._say("Command sent");
    } catch (err) {
      this._say(err?.message || "The door did not answer");
    }
  }
}

if (!customElements.get("comelit-cloud-card")) {
  customElements.define("comelit-cloud-card", ComelitCloudCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "comelit-cloud-card",
    name: "Comelit intercom",
    description: "See the caller, talk and open the door",
    documentationURL: "https://github.com/ben-broadley/ha-comelit-cloud",
  });
}
