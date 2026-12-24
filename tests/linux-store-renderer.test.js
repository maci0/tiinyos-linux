const bundleAsset = require("../linux/bundle-asset");
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");
const {execFile} = require("node:child_process");
const run = require("node:util").promisify(execFile);
const {adaptStoreArtwork, adaptSidebar, adaptStore, adaptCatalogController, adaptWebDownloads, getReleases, createLinuxDownloads, bundledAssetPath} = require("../linux/agent-store");

async function exerciseStore(platform, assets) {
  const outlet = document.getElementById("result");
  const errors = [];
  try {
    const [{AgentStoreEntry}, {tn:dom, d:Notifications}, {n:react}] = await Promise.all([
      import(platform === "linux" ? "/linux-store.js" : "/" + assets.store),
      import("/" + assets.styles), import("/" + assets.react),
    ]);
    const catalog = await (await fetch("/catalog")).json();
    let inventory = [];
    window.tiinyLinuxInventory = async () => inventory;
    const panels = [];
    const api = {
      platform,
      getAppInfo: async () => ({ok:true, value:{platform, nativeArchitecture:platform === "darwin" ? "arm64" : "x64"}}),
      agentCatalog:{read:async () => ({ok:true, value:catalog}), onVisibilityChanged:() => () => {}, cancel:async () => {}},
      openAgentModelPanel:async generation => { panels.push(generation); return {ok:true}; },
    };
    const entry = {page:"workspace", phase:"idle", authorityGeneration:1, targetGeneration:1};
    const host = document.getElementById("fixture");
    const root = dom().createRoot(host, {onUncaughtError:error => errors.push(error.message)});
    const h = react().createElement;
    const readDetailLikes = page => page.querySelector(".agent-store-meta .agent-store-glyph")?.parentElement?.textContent;
    const checks = [];
    let cardOrder;
    async function until(read, label, tries = 100) {
      while (tries-- > 0) {
        if (errors.length) throw Error(errors[0]);
        const value = read();
        if (value) return value;
        await new Promise(resolve => setTimeout(resolve, 30));
      }
      throw Error("Timed out waiting for " + label + ": " + host.innerText.slice(-400));
    }
    if (platform === "linux") {
      const refresh = Promise.withResolvers();
      const requests = [];
      const cached = {...catalog, apps:catalog.apps.filter(app => !["Odysseus","Open WebUI"].includes(app.name))};
      const saved = {...catalog, apps:catalog.apps.filter(app => app.name !== "Odysseus")};
      let displayed = cached;
      const slowApi = {...api, agentCatalog:{...api.agentCatalog, read:({fresh}) => {
        requests.push(fresh);
        return fresh ? refresh.promise : Promise.resolve({ok:true, value:displayed, refresh:true});
      }}};
      root.render(h(Notifications, {key:"cold-open"}, h(AgentStoreEntry, {api:slowApi, entry})));
      const card = label => host.querySelector('.agent-store-card[aria-label="' + label + '"]');
      await until(() => requests.includes(true) && card("n8n"), "cached Store grid during a pending refresh");
      if (card("Odysseus") || host.querySelector(".agent-store-refresh")) throw Error("Incorrect pending catalog display");
      card("n8n").click();
      await until(() => host.querySelector(".agent-store-detail h2")?.textContent === "n8n", "open cached agent while refreshing");
      if (card("Open WebUI")) throw Error("Saved listing appeared before the cache was read");
      displayed = saved;
      window.dispatchEvent(new Event("tiiny-linux:catalog-changed"));
      await until(() => card("Open WebUI"), "saved catalog while the device refresh is pending");
      if (card("Odysseus") || host.querySelector(".agent-store-detail h2")?.textContent !== "n8n")
        throw Error("Saved cache lost the open detail or replaced the live refresh");
      refresh.resolve({ok:true, value:catalog});
      await until(() => card("Odysseus"), "new listing after background refresh");
      if (host.querySelector(".agent-store-detail h2")?.textContent !== "n8n" || requests.join(",") !== "false,true,false")
        throw Error("Refreshing the Store lost the open detail or duplicated a read");
      displayed = saved;
      window.dispatchEvent(new Event("tiiny-linux:catalog-changed"));
      await until(() => !card("Odysseus") && card("Open WebUI"), "withdrawn listing removed while viewing n8n");
      if (host.querySelector(".agent-store-detail h2")?.textContent !== "n8n" || requests.join(",") !== "false,true,false,false")
        throw Error("A background publication lost the open detail or requested the device catalog again");
      const reopened = [];
      const reopenApi = {...api, agentCatalog:{...api.agentCatalog, read:({fresh}) => {
        reopened.push(fresh);
        return fresh ? new Promise(() => {}) : Promise.resolve({ok:true, value:saved, refresh:true});
      }}};
      root.render(h(Notifications, {key:"reopened"}, h(AgentStoreEntry, {api:reopenApi, entry})));
      await until(() => reopened.includes(true) && !host.querySelector(".agent-store-detail") && card("Open WebUI"), "reopen during a stalled refresh");
      if (card("Odysseus") || host.querySelector(".agent-store-refresh") || reopened.join(",") !== "false,true")
        throw Error("Reopening the Store lost the displayed catalog or started multiple refreshes");
      // The profile can publish newer counts while the initial desktop IPC read is failing.
      const firstRead = Promise.withResolvers(), attempts = [];
      const updated = {...catalog, apps:catalog.apps.map(app => app.name === "n8n" ? {...app,catalogLikes:0} : app)};
      const recovering = {...api, agentCatalog:{...api.agentCatalog, read:({fresh}) => {
        attempts.push(fresh);
        return attempts.length === 1 ? firstRead.promise : Promise.resolve({ok:true, value:updated, refresh:!fresh});
      }}};
      root.render(h(Notifications, {key:"reopen-with-update"}, h(AgentStoreEntry, {api:recovering, entry})));
      await until(() => attempts.length === 1, "initial catalog request");
      window.dispatchEvent(new Event("tiiny-linux:catalog-changed"));
      firstRead.resolve({ok:false,error:"unavailable"});
      const n8n = await until(() => card("n8n")?.querySelector("small")?.textContent === "0" && card("n8n"),
        "new like count after the first catalog read failed");
      n8n.click();
      await until(() => host.querySelector(".agent-store-meta .agent-store-glyph")?.parentElement.textContent === "0",
        "new count on the reopened detail page");
      if (attempts.join(",") !== "false,false,true") throw Error("Missed or repeated catalog refresh after recovery");
      const learn = catalog.apps.find(app => app.id === "LearnHarness");
      const initialCatalog = Promise.withResolvers();
      const pendingApi = {...api,agentCatalog:{...api.agentCatalog,read:()=>initialCatalog.promise}};
      root.render(h(Notifications,{key:"pending-detail"},h(AgentStoreEntry,{api:pendingApi,entry,reducedMotion:true})));
      (await until(() => !card("n8n") && card(learn.name),"local LearnHarness before the device catalog arrives")).click();
      const offline = await until(() => host.querySelector(".agent-store-detail h2")?.textContent === learn.name &&
        host.querySelector(".agent-store-detail"),"LearnHarness detail while the catalog is pending");
      const types = offline.querySelector(".agent-store-requirement-types")?.textContent || "";
      if (!offline.textContent.includes(learn.description) || !types || readDetailLikes(offline) !== String(learn.catalogLikes))
        throw Error("Pending LearnHarness lost its published description, like count or requirements");
      const minimums = page => page.querySelector(".agent-store-minimum-versions")?.textContent || "";
      if (!Object.values(learn.minimumVersions).every(v => minimums(offline).includes(v)))
        throw Error("Pending LearnHarness detail lost its published minimum versions");
      await until(() => offline.querySelector(".agent-store-preview img")?.naturalWidth,"bundled LearnHarness preview before catalog refresh");
      offline.querySelector(".agent-store-preview").click();
      await until(() => host.querySelector(".agent-screenshot-detail"), "open LearnHarness gallery before catalog refresh");
      const revised = {...learn,description:"Updated LearnHarness description",catalogLikes:0,minimumVersions:{app:"1.2.0",service:"0.2.0"}};
      initialCatalog.resolve({ok:true,value:{...catalog,apps:catalog.apps.map(app=>app.id===learn.id?revised:app)}});
      await until(() => card("n8n") && host.querySelector(".agent-store-detail")?.textContent.includes(revised.description),
        "refresh the open detail from the new catalog");
      const refreshedGallery = host.querySelector(".agent-screenshot-detail");
      if (!refreshedGallery) throw Error("Catalog refresh closed the LearnHarness gallery");
      refreshedGallery.querySelector("header button").click();
      await until(() => !host.querySelector(".agent-screenshot-detail"), "return to refreshed LearnHarness detail");
      if (!Object.values(revised.minimumVersions).every(v => minimums(host).includes(v)) ||
          host.querySelector(".agent-store-requirement-types")?.textContent !== types ||
          readDetailLikes(host.querySelector(".agent-store-detail")) !== "0")
        throw Error("Catalog refresh changed equivalent warnings or kept the old like count");
      host.querySelector(".agent-store-back").click();
      await until(() => document.activeElement === card(learn.name), "return keyboard focus to the LearnHarness card after refresh");
      const manual = [], retryRead = Promise.withResolvers();
      const retryApi = {...api, agentCatalog:{...api.agentCatalog, read:({fresh}) => {
        manual.push(fresh);
        return fresh ? retryRead.promise : Promise.resolve({ok:false,error:"unavailable"});
      }}};
      root.render(h(Notifications, {key:"retry-offline"}, h(AgentStoreEntry, {api:retryApi, entry})));
      await until(() => host.querySelector(".agent-store-service-status button"), "unavailable Store");
      (await until(() => card(learn.name), "browse bundled cards while the catalog is unavailable")).click();
      await until(() => host.querySelector(".agent-store-detail h2")?.textContent === learn.name, "offline LearnHarness details");
      host.querySelector(".agent-store-back").click();
      const retry = await until(() => !host.querySelector(".agent-store-detail") && host.querySelector(".agent-store-service-status button"), "Retry on unavailable Store");
      if (retry.innerText !== "Retry") throw Error("Missing Retry label");
      retry.click();
      await until(() => manual.includes(true), "retry started");
      retryRead.resolve({ok:true,value:catalog});
      await until(() => card("n8n") && !host.querySelector(".agent-store-service-status"), "Store recovered after retry");
      if (manual.join(",") !== "false,true") throw Error("Retry started duplicate requests");
      // Coopanion has a local listing, two bundled previews, and no separate author avatar.
      const coop = await until(() => !host.querySelector(".agent-store-detail") && card("Odysseus") && card("Coopanion"), "Coopanion in the Store");
      if (!coop.querySelector("small[title]")?.innerText.includes("—")) throw Error("Unreported tile likes have no label");
      const icon = coop.querySelector(".agent-artwork img").src;
      coop.click();
      const detail = await until(() => host.querySelector(".agent-store-detail h2")?.textContent === "Coopanion" && host.querySelector(".agent-store-detail"), "Coopanion detail");
      if (!detail.querySelector(".agent-store-meta [title]")?.innerText.includes("—")) throw Error("Unreported detail likes have no label");
      const preview = detail.querySelector(".agent-store-preview");
      await until(() => preview?.querySelector("img")?.naturalWidth, "Coopanion preview");
      preview.click();
      const gallery = await until(() => host.querySelector(".agent-screenshot-detail"), "open screenshot viewer");
      const picture = () => gallery.querySelector(".agent-screenshot-image img");
      const first = await until(() => picture()?.naturalWidth && picture().src, "first full-size preview");
      if (gallery.querySelector("header img")?.src !== icon) throw Error("Screenshot viewer lost the agent icon");
      gallery.querySelector('button[data-direction="next"]').click();
      await until(() => picture()?.naturalWidth && picture().src !== first, "second full-size preview");
      gallery.querySelector("header button").click();
      await until(() => !host.querySelector(".agent-screenshot-detail") && !detail.hidden, "return to agent details");
      if (detail.querySelector(".agent-store-author-avatar img")?.src !== icon) throw Error("Missing author artwork fallback");
      // TiinyOS installs editor extensions on macOS and Windows only.
      const listed = catalog.apps.filter(app => app.platforms.some(platform => platform.name !== "extension"));
      if (host.querySelectorAll(".agent-store-card").length !== listed.length + 7)
        throw Error("Linux Store grid has missing or duplicate listings");
      for (const name of ["Tiiny Studio","ZCode","Memmy CLI","Gauntlet","Microagent"]) {
        host.querySelector(".agent-store-back").click();
        const tile = await until(() => !host.querySelector(".agent-store-detail") && card(name), name + " tile");
        if (!tile.querySelector("small[title]")?.innerText.includes("—")) throw Error(name + " tile lacks like status");
        tile.click();
        await until(() => host.querySelector(".agent-store-detail h2")?.textContent === name &&
          host.querySelector(".agent-store-meta [title]")?.textContent.includes("—"), name + " detail like status");
      }
      const {FixturePromotions, LinuxStoreIcon, linuxPromotions, previewSource} = await import("/linux-store.js");
      const craft = catalog.apps.find(app => app.id === "CraftAnything");
      const updatedIcon = "https://files.tiinycdn.com/updated-icon.png";
      const iconReads = [];
      const artwork = {resume(){}, async acquire(ref) {
        iconReads.push(ref);
        if (ref === updatedIcon) return {src:first,release(){},updateVisibility(){}};
      }};
      const renderIcon = reference => root.render(h(LinuxStoreIcon, {app:{...craft,linuxIcon:icon},
        reference,port:artwork,use:"icon",active:true,eager:true}));
      renderIcon(craft.icon);
      await until(() => host.querySelector("img")?.src === icon, "square Craft Anything icon");
      renderIcon(updatedIcon);
      await until(() => iconReads.includes(updatedIcon) && host.querySelector("img")?.src === first, "new publisher artwork");
      const unavailable = updatedIcon + "?missing";
      renderIcon(unavailable);
      await until(() => iconReads.includes(unavailable) && host.querySelector("img")?.src === icon, "offline icon fallback");
      if (iconReads.includes(craft.icon)) throw Error("Fetched the known cropped Craft Anything wordmark");
      const privateSlide = catalog.promotions.find(p => p.image.startsWith("http://10.77.61.68:9999/"));
      const publicSlide = catalog.promotions.find(p => p.image.startsWith("https://") &&
        new URL(p.image).pathname === new URL(privateSlide.image).pathname);
      const requested = [], opened = [];
      const port = {resume(){}, async acquire(reference) {
        requested.push(reference);
        if (reference === publicSlide.image) return {src:icon,release(){},updateVisibility(){}};
      }};
      // This fixture exercises the visible carousel without desktop layout or scrolling.
      const observer = window.IntersectionObserver;
      window.IntersectionObserver = undefined;
      root.render(h(FixturePromotions, {previewSource, promotions:linuxPromotions([privateSlide, publicSlide]), icons:{}, artwork:port,
        active:true, reducedMotion:true, surface:"desktop", resolveTarget:link => ({id:link,name:link}),
        openTarget:app => opened.push(app.id)}));
      const banner = link => {
        const button = host.querySelector(".agent-store-promotion-open");
        return button?.getAttribute("aria-label")?.includes(link) && !button.disabled ? button : undefined;
      };
      (await until(() => banner(privateSlide.link), "KiloCode promotion using published artwork")).click();
      host.querySelector('.agent-store-promotion .agent-store-arrow-next').click();
      (await until(() => banner(publicSlide.link), "next promotion sharing the artwork")).click();
      const remoteBanner = Promise.withResolvers();
      const stalled = {resume(){}, async acquire(){return remoteBanner.promise}};
      const slides = catalog.promotions.filter(slide=>slide.image.startsWith("https://"));
      const offlineOpens = [];
      const offlineCarousel = reducedMotion => h(FixturePromotions,{key:"offline-promotions",previewSource,promotions:linuxPromotions(slides),icons:{},artwork:stalled,
        active:true,reducedMotion,surface:"desktop",resolveTarget:link=>({id:link,name:link}),
        openTarget:app=>offlineOpens.push(app.id)});
      const replaced = host.querySelector(".agent-store-promotion");
      root.render(offlineCarousel(true));
      const bannerImage = () => host.querySelector(".agent-store-promotion-track > .agent-artwork > img");
      const firstBanner=await until(()=>!replaced.isConnected && bannerImage()?.src.includes("tiiny-linux-catalog-") && bannerImage().naturalWidth &&
        banner(slides[0].link),"published banner during a stalled artwork read");
      firstBanner.click();
      const center = () => bannerImage()?.src;
      const side = direction => {
        const img = host.querySelector('.agent-store-promotion-side[data-side="'+direction+'"] img');
        return img?.naturalWidth && img.src;
      };
      await until(() => side("previous") && side("next"), "both adjacent publisher banners during a stalled read");
      const firstSrc = center(), nextSrc = side("next");
      for (const slide of slides.slice(1)) {
        host.querySelector('.agent-store-promotion .agent-store-arrow-next').click();
        (await until(()=>bannerImage()?.naturalWidth && banner(slide.link),"offline promotion "+slide.link)).click();
      }
      if (offlineOpens.join()!==slides.map(slide=>slide.link).join()) throw Error("Offline banners opened the wrong listings");
      host.querySelector('.agent-store-promotion .agent-store-arrow-next').click();
      await until(() => center() === firstSrc && side("next") === nextSrc, "cached promotion wraparound");
      root.render(offlineCarousel(false));
      await until(() => banner(slides[1].link) && center() === nextSrc && side("previous") === firstSrc,
        "automatic advance with artwork still pending", 260);
      remoteBanner.resolve(undefined);
      window.IntersectionObserver = observer;
      if (requested.includes(privateSlide.image) || opened.join() !== [privateSlide.link, publicSlide.link].join())
        throw Error("Promotion artwork changed the destination or used the unreachable address");
    }
    for (const app of catalog.apps.filter(row => row.modelTypes?.length &&
        (platform !== "linux" || row.platforms.some(target => target.name !== "extension")))) {
      const id = app.id;
      const intent = {catalogId:id, fromStore:true, revision:checks.length + 1};
      const installed = id === "wa-tiinymusic" ? [
        {model:{id:"Qwen/Qwen3.8-27B",label:"Qwen3.8-27B",installation:"installed"},owned:{type:"Image-Text-to-Text"}},
        {model:{id:"tencent/SongGeneration-v2-large",label:"SongGeneration-v2-large",installation:"installed"},owned:{type:"Music Generation"}},
        {model:{id:"Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",label:"Qwen3-TTS",installation:"installed"},owned:{type:"Text-to-Speech"}},
      ] : app.modelTypes.map(type => ({model:{id:type,label:type,installation:"installed"},owned:{type}}));
      for (const state of ["missing", "not-loaded", "active", "not-loaded"]) {
        const models = {availability:"connected", generation:17, catalogStatus:"ready", runtimeStatus:"available",
          choices:state === "missing" ? [] : installed, runtimeModels:{running:state === "active" ? installed.map(row => row.model.id) : [], pending:[]}};
        root.render(h(Notifications, null, h(AgentStoreEntry, {api, entry, models, detailIntent:intent, reducedMotion:true})));
        const detail = await until(() => {
          const page = host.querySelector(".agent-store-detail");
          const chips = page && [...page.querySelectorAll(".agent-store-requirement-types [data-state]")];
          return page?.innerText.includes(app.name) && chips.length && chips.every(c => c.dataset.state === state) && page;
        }, id + " " + state);
        const alert = detail.querySelector(".agent-store-requirement-alert");
        if (app.minimumVersions && !Object.values(app.minimumVersions).every(v =>
          detail.querySelector(".agent-store-minimum-versions")?.textContent.includes(v)))
          throw Error(platform + " is missing the published minimum versions for " + id);
        if (id === "tiiny-meeting") {
          const expected = {linux:"272.6 MB", darwin:"152.5 MB", win32:"161.9 MB"};
          if (detail.querySelector(".agent-store-download-size")?.textContent !== expected[platform])
            throw Error(platform + " TiinyMeeting shows the wrong download size");
        }
        const tile = [...host.querySelectorAll(".agent-store-card")].find(el =>
          el.querySelector("strong")?.textContent === detail.querySelector("h2")?.textContent);
        cardOrder ??= [...host.querySelectorAll(".agent-store-card strong")].map(el => el.textContent);
        if (!tile || ![...detail.querySelectorAll("p")].some(p => p.textContent === app.description))
          throw Error(id + " is missing its publisher description");
        const detailLikes = readDetailLikes(detail);
        const tileLikes = tile?.querySelector(".agent-store-card-heart")?.parentElement.textContent;
        if (detailLikes !== String(app.catalogLikes) || tileLikes !== detailLikes)
          throw Error(id + " like count differs on the tile or detail page: " + [tileLikes,detailLikes,app.catalogLikes].join("/"));
        if (state === "active" && alert) throw Error(id + " still asks to load an active model");
        if (state === "missing" && !alert?.innerText.includes("Download")) throw Error(id + " lacks Download");
        if (state === "not-loaded") {
          const before = panels.length;
          alert.querySelector("button").click();
          if (panels.length !== before + 1 || panels.at(-1) !== 17) throw Error(id + " Manage failed");
        }
        checks.push([id, state, detail.querySelector(".agent-store-requirement-types").innerText, alert?.innerText ?? ""]);
      }
      if (id === "wa-tiinymusic") {
        const models = {availability:"connected",generation:17,catalogStatus:"ready",runtimeStatus:"available",
          choices:installed,runtimeModels:{running:[installed[1].model.id],pending:[]}};
        root.render(h(Notifications,null,h(AgentStoreEntry,{api,entry,models,detailIntent:intent,reducedMotion:true})));
        await until(() => {
          const page = host.querySelector(".agent-store-detail");
          const chips = page?.querySelector(".agent-store-requirement-types");
          return chips?.querySelector('[data-state="active"]')?.textContent.includes("Music") &&
            chips.querySelector('[data-state="not-loaded"]')?.textContent.includes("Text") &&
            page.querySelector(".agent-store-requirement-alert button")?.textContent.includes("Manage");
        }, "TiinySound requires a text model when only SongGeneration is loaded");
      }
    }
    if (platform === "linux") {
      const {FixtureSidebar, FixtureDownloads, downloadSubtitle, projectSidebar, selectedAgent} = await import("/" + assets.index);
      const {s:Artwork} = await import("/" + assets.artwork);
      const musicApp = catalog.apps.find(app=>app.id === "wa-tiinymusic");
      const reference = musicApp.screenshots[0];
      const reply = Promise.withResolvers();
      const port = {resume(){},acquire:()=>reply.promise};
      const render = (ref,source,active=true) => root.render(h(Artwork,{
        reference:ref,port:source,use:"presentation",active,eager:true,
      }));
      const packaged = () => {
        const img=host.querySelector("img");
        return img?.naturalWidth && img.src.includes("/assets/tiiny-linux-catalog-") && img;
      };
      render(reference,port);
      await until(packaged,"TiinyMusic preview while publisher artwork is pending");
      const liveSrc="/assets/tiiny-linux-coopanion-1.webp";
      reply.resolve({src:liveSrc,release(){},updateVisibility(){}});
      await until(()=>host.querySelector("img")?.getAttribute("src") === liveSrc,"full-resolution response replaces preview");
      const offline = {resume(){},async acquire(){throw Error("fixture offline")}};
      render(reference,offline);
      await until(packaged,"TiinyMusic preview after publisher failure");
      render(reference+"?revision=2",offline);
      await until(()=>!host.querySelector("img"),"changed gallery reference retires the previous picture");
      for (const app of [musicApp,catalog.apps.find(app=>app.id==="wa-tiinyvisuals")]) {
        root.render(h(Notifications,{key:app.id},h(AgentStoreEntry,{api,entry,
          detailIntent:{catalogId:app.id,fromStore:true,revision:1},reducedMotion:true})));
        const open = await until(()=>{
          const button=host.querySelector(".agent-store-preview");
          return button && !button.disabled && button.querySelector("img")?.naturalWidth && button;
        },app.name+" opens its gallery while the artwork service is unavailable");
        open.click();
        const gallery=await until(()=>host.querySelector(".agent-screenshot-detail"),"full gallery");
        const pictures=new Set();
        for (let i=0;i<app.screenshots.length;i++) {
          const src=await until(()=>{
            const image=gallery.querySelector(".agent-screenshot-image img");
            return image?.naturalWidth && !pictures.has(image.src) && image.src;
          },app.name+" screenshot "+i);
          pictures.add(src);
          gallery.querySelector('button[data-direction="next"]').click();
        }
      }
      const intent = {catalogId:"LearnHarness", fromStore:true, revision:30};
      function WorkspaceSidebar({detail, onSelect, preferences, nativeEntries=[], connected=true}) {
        const state = projectSidebar("workspace",true,{status:"ready",entries:[]},{status:"ready",entries:nativeEntries});
        return h(FixtureSidebar,{...state,expanded:true,connected,api:preferences,scope:entry,selected:selectedAgent(state,detail,"agent-store"),onSelect,onBrowse:()=>{}});
      }
      const sidebar = h(WorkspaceSidebar);
      const store = h(AgentStoreEntry, {api, entry, detailIntent:intent, reducedMotion:true});
      const localRead=Promise.withResolvers();
      window.tiinyLinuxInventory=()=>localRead.promise;
      const startup=nativeEntries=>root.render(h(Notifications,{key:"inventory-startup"},h(WorkspaceSidebar,{nativeEntries})));
      startup([]);
      await until(()=>host.querySelector(".my-agents-list"),"sidebar mount");
      if (!host.querySelector('.my-agents-list[aria-busy="true"]') || host.querySelector(".my-agents-browse"))
        throw Error("My Agents offered Browse agents before checking Linux installations");
      const deviceRow={catalogId:"wa-tiinymusic",label:"TiinySound"};
      startup([deviceRow]);
      await until(()=>host.querySelector('[data-my-agent-id="wa-tiinymusic"]'),"device agent while launcher inventory is pending");
      localRead.resolve([{catalogId:"CraftAnything",label:"Craft Anything",canUninstall:true}]);
      await until(()=>host.querySelector('[data-my-agent-id="CraftAnything"]') && host.querySelector('[data-my-agent-id="wa-tiinymusic"]'),
        "restored launcher and device agents together");
      const offlineRows = [deviceRow, {catalogId:"wa-tiinyvisuals",label:"TiinyVision"}];
      root.render(h(Notifications,{key:"offline-icons"},h(WorkspaceSidebar,{nativeEntries:offlineRows,connected:false})));
      await until(()=>offlineRows.every(({catalogId})=>
        host.querySelector(`[data-my-agent-id="${catalogId}"] img`)?.naturalWidth), "bundled icons for disconnected Tiiny agents");
      startup([]);
      window.tiinyLinuxInventory=async()=>[];
      window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
      await until(()=>host.querySelector(".my-agents-browse") && !host.querySelector(".my-agents-entry"),"Browse agents after confirmed empty inventory");
      window.tiinyLinuxInventory=async()=>inventory;
      // Remount with no confirmed inventory, then exercise the real detail and sidebar together.
      inventory = null;
      root.render(h(Notifications, {key:"inventory"}, sidebar, store));
      const button = label => [...host.querySelectorAll(".agent-store-detail button")].find(b => b.innerText === label);
      const row = () => host.querySelector('[data-my-agent-id="learnharness"]');
      await until(() => button("Retry"), "agent detail can retry an initial inventory failure");
      const retry = await until(() => host.querySelector(".my-agents-list button")?.textContent==="Retry" &&
        host.querySelector(".my-agents-list button"), "My Agents can retry an initial inventory failure");
      inventory = [{catalogId:"learnharness", label:"LearnHarness", canUninstall:true}];
      retry.click();
      await until(() => button("Open") && button("Uninstall") && row(), "inventory recovery");
      inventory = [{...inventory[0],opening:true}];
      window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
      await until(() => button("Opening…")?.disabled && button("Uninstall")?.disabled && row(), "preparing installed agent");
      inventory = [{...inventory[0],opening:false}];
      window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
      await until(() => button("Open") && !button("Open").disabled && !button("Uninstall").disabled, "launch handoff");
      const publisher = catalog.apps.find(app => app.id === "LearnHarness").platforms[0].authors.join(", ");
      if (!host.querySelector(".agent-store-author")?.textContent.includes(publisher))
        throw Error("Installed Linux detail lost the catalog publisher");
      window.tiinyLinuxInventory = async () => { throw Error("IPC unavailable"); };
      window.dispatchEvent(new Event("focus"));
      await new Promise(resolve => setTimeout(resolve, 100));
      if (!button("Open") || !row()) throw Error("Transient failure removed a confirmed installation");
      window.tiinyLinuxInventory = async () => [];
      window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
      await until(() => button("Get") && !row(), "confirmed uninstall");
      window.tiinyLinuxInventory = async () => inventory;
      inventory = [{catalogId:"learnharness",linuxAgent:"learnharness",label:"LearnHarness",canUninstall:true}];
      const navigationCatalog = Promise.withResolvers();
      const navigationApi = {...api,agentCatalog:{...api.agentCatalog,read:()=>navigationCatalog.promise}};
      function SidebarNavigation({nativeEntries}) {
        const [detail,setDetail] = react().useState(), [intent,setIntent] = react().useState();
        return h(react().Fragment,null,h(WorkspaceSidebar,{detail:detail?.catalogId,nativeEntries,
          onSelect:catalogId=>setIntent({catalogId,fromStore:false,revision:1})}),
          h(AgentStoreEntry,{api:navigationApi,entry,detailIntent:intent,onDetailChange:setDetail,reducedMotion:true}));
      }
      const navigate = nativeEntries => root.render(h(Notifications,{key:"sidebar-nav"},h(SidebarNavigation,{nativeEntries})));
      navigate([]);
      (await until(row,"local LearnHarness sidebar button")).click();
      await until(() => host.querySelector(".agent-store-detail h2")?.textContent === "LearnHarness" &&
        row()?.getAttribute("aria-current") === "page","opened local agent is the selected workspace navigation row");
      navigationCatalog.resolve({ok:true,value:catalog});
      await until(() => host.querySelector('.agent-store-card[aria-label="n8n"]') &&
        row()?.getAttribute("aria-current") === "page","catalog refresh keeps the sidebar selection");
      navigate([{catalogId:"LearnHarness",label:"LearnHarness"}]);
      await until(() => !row() && host.querySelector('[data-my-agent-id="LearnHarness"][aria-current="page"]'),
        "native inventory and the local sidebar share a single selected LearnHarness entry");
      const localRows = ["LearnHarness","tradingAgents","pi"].map(catalogId => ({catalogId,label:catalogId,canUninstall:true}));
      inventory = localRows;
      let preferences = {order:["tradingAgents","LearnHarness","pi"],hidden:["LearnHarness"]};
      const prefApi = {read:async()=>({ok:true,value:preferences}),save:async(_scope,value)=>({ok:true,value:preferences=value})};
      const renderPrefs = nativeEntries => root.render(h(Notifications,{key:"sidebar-prefs"},h(WorkspaceSidebar,{preferences:prefApi,nativeEntries})));
      const visibleIds = () => [...host.querySelectorAll(".my-agents-entry")].map(el=>el.dataset.myAgentId).join();
      renderPrefs([]);
      await until(()=>visibleIds()==="tradingAgents,pi","saved order and hidden launcher installation");
      host.querySelector(".my-agents-manage").click();
      const checkbox = () => document.querySelector('.my-agents-edit-list [data-my-agent-id="LearnHarness"] [role="checkbox"]');
      await until(()=>checkbox()?.getAttribute("aria-checked")==="false","hidden launcher entry in the editor");
      renderPrefs(localRows.map(({catalogId})=>({catalogId,label:catalogId+" (publisher)"})));
      await until(()=>checkbox()?.closest("li").textContent.includes("(publisher)"),"publisher inventory in open sidebar editor");
      checkbox().click();
      await until(()=>checkbox()?.getAttribute("aria-checked")==="true","mark LearnHarness visible");
      document.querySelector(".my-agents-done").click();
      await until(()=>visibleIds()==="tradingAgents,LearnHarness,pi" && !preferences.hidden.length,"save visibility after native detection");
      renderPrefs([]);
      await until(()=>visibleIds()===preferences.order.join() && !host.textContent.includes("(publisher)"),"keep the saved edit when returning to launcher inventory");
      for (const [id,label] of [["pi","Pi"],["oh-my-pi","Oh My Pi"]]) {
        inventory = [{catalogId:id,label,canUninstall:true,updateAvailable:true}];
        root.render(h(Notifications, {key:"previous-"+id}, sidebar, h(AgentStoreEntry, {
          api, entry, detailIntent:{catalogId:id,fromStore:true,revision:1}, reducedMotion:true,
        })));
        await until(() => button("Open") && button("Update")?.dataset.action === "install" &&
          button("Uninstall") && host.querySelector(`[data-my-agent-id="${id}"]`), label+" upgrade and launch actions");
        inventory = [{...inventory[0], installing:true, progress:"Downloading…", downloadId:id+"-upgrade"}];
        window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
        await until(() => button("Cancel")?.dataset.downloadId === id+"-upgrade" &&
          host.querySelector(`[data-my-agent-id="${id}"]`), label+" remains in My Agents during upgrade");
        const paused={id:id+"-upgrade",linuxAgent:id,agentId:id,label,phase:"paused",progress:38,status:"Paused",canResume:true,canCancel:true};
        window.tiinyLinuxDownloads=async()=>({revision:1,tasks:[paused]});
        inventory=[{linuxAgent:id,catalogId:id,label,canUninstall:true,updateAvailable:true}];
        root.render(h(Notifications,{key:"reopen-paused-"+id},sidebar,h(AgentStoreEntry,{
          api,entry,detailIntent:{catalogId:id,fromStore:true,revision:2},reducedMotion:true}),h(FixtureDownloads,{state:{},controller:{}})));
        const pausedButton=action=>host.querySelector('.agent-store-detail [data-linux-control="'+action+'"] button');
        await until(()=>pausedButton("resume") && pausedButton("cancel") && button("Open")?.dataset.action==="run" &&
          button("Uninstall")?.dataset.action==="uninstall" && !button("Update") && !button("Get") &&
          host.querySelector(`[data-my-agent-id="${id}"]`),label+" installed version and saved update after restart");
        await new Promise(resolve=>setTimeout(resolve,400));
        host.querySelector(".recent-downloads-trigger").click();
        const transferRow=()=>document.querySelector(`[data-native-agent-task="${paused.id}"]`);
        await until(()=>transferRow()?.querySelector('[data-linux-control="resume"] button:not(:disabled)'),label+" saved update in Downloads");
        inventory=[{...inventory[0],opening:true}];
        window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
        await until(()=>button("Opening…")?.disabled && pausedButton("resume")?.disabled && pausedButton("cancel")?.disabled &&
          transferRow()?.querySelector('[data-linux-control="resume"] button:disabled') && transferRow()?.querySelector('button[data-kind="stop"]:disabled'),
          label+" blocks transfer controls during launch handoff");
        inventory=[{...inventory[0],opening:false}];
        window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
        await until(()=>button("Open") && !pausedButton("resume")?.disabled && transferRow()?.querySelector('button[data-kind="stop"]:not(:disabled)'),
          label+" can resume or cancel after launch");
        window.tiinyLinuxDownloads=async()=>({revision:2,tasks:[]});
        window.dispatchEvent(new CustomEvent("tiiny-linux-downloads",{detail:{revision:2,tasks:[]}}));
        inventory = [{catalogId:id,label,canUninstall:true,updateAvailable:false}];
        window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
        await until(() => button("Open") && !button("Update") && button("Uninstall"), label+" finished upgrading");
      }
      const oldCatalog = {...catalog, apps:catalog.apps.filter(app => !["pi","LearnHarness"].includes(app.id))};
      const oldApi = {...api,agentCatalog:{...api.agentCatalog,read:async()=>({ok:true,value:oldCatalog})}};
      const observer = window.IntersectionObserver;
      window.IntersectionObserver = undefined;
      for (const id of ["pi","learnharness"]) {
        inventory = [{catalogId:id,canUninstall:true}];
        const published = catalog.apps.find(app => app.id.toLowerCase() === id);
        const previous = host.querySelector(".agent-store-detail");
        root.render(h(Notifications,{key:"offline-"+id},sidebar,h(AgentStoreEntry,{
          api:oldApi,entry,detailIntent:{catalogId:id,fromStore:true,revision:1},reducedMotion:true,
        })));
        const preview = await until(() => {
          const page = host.querySelector(".agent-store-detail");
          const image = page?.querySelector(".agent-store-preview img");
          return page !== previous && page?.querySelector("h2")?.textContent === published.name && image?.naturalWidth && image;
        },id+" cached publisher preview");
        const publisher = published.platforms[0];
        await until(() => host.querySelector(".agent-store-author-avatar img")?.naturalWidth &&
          host.querySelector(".agent-store-author")?.innerText.includes(publisher.authors.join(", ")), id+" cached publisher");
        if (!preview.src.includes("/assets/tiiny-linux-catalog-") ||
            !host.querySelector(".agent-store-author-avatar img").src.includes("/assets/tiiny-linux-catalog-"))
          throw Error(id + " lost its catalog artwork");
        preview.closest("button").click();
        const gallery = await until(() => host.querySelector(".agent-screenshot-detail"),id+" cached gallery");
        for (let index=0; index<published.screenshots.length; index++) {
          await until(() => gallery.querySelector('.agent-screenshot-frame[aria-label="Screenshot '+(index+1)+'"] img')?.naturalWidth,id+" gallery image "+index);
          gallery.querySelector('button[data-direction="next"]').click();
        }
      }
      window.IntersectionObserver = observer;
      const memmy = {catalogId:"memmy", label:"Memmy CLI", incompleteRemoval:true, canUninstall:true};
      inventory = [memmy];
      root.render(h(Notifications, {key:"memmy-recovery"}, sidebar, h(AgentStoreEntry, {
        api, entry, detailIntent:{catalogId:"memmy",fromStore:true,revision:31}, reducedMotion:true,
      })));
      const finish = await until(() => button("Finish uninstall"), "resume Memmy removal");
      if (finish.dataset.action !== "uninstall" || finish.dataset.linuxAgent !== "memmy" ||
          button("Open") || button("Get") || host.querySelector('[data-my-agent-id="memmy"]'))
        throw Error("Incomplete Memmy removal appears as an installed or installable agent");
      inventory = [{...memmy,canUninstall:false}];
      window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
      await until(() => host.innerText.includes("Uninstall paused.") && !button("Finish uninstall"), "blocked Memmy cleanup");
      inventory = [];
      window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
      await until(() => button("Get") && !host.innerText.includes("Uninstall paused."), "Memmy after cleanup");
      for (const [id,launcher] of [["memmy","memmy"],["HermesAgent","hermes"]]) {
        inventory = [{catalogId:id,canUninstall:false}];
        root.render(h(Notifications,{key:"external-"+id},sidebar,h(AgentStoreEntry,{
          api,entry,detailIntent:{catalogId:id,fromStore:true,revision:32},reducedMotion:true,
        })));
        const remove = await until(() => button("Open")?.dataset.linuxAgent === launcher &&
          host.querySelector('.agent-store-detail button[aria-label="Delete agent"]'), id+" external uninstall control");
        remove.click();
        const dialog = await until(() => host.querySelector("dialog.native-agent-manual[open]"), id+" manual uninstall dialog");
        if (!dialog.textContent.includes("Manual uninstall required") || dialog.querySelector("[data-action]") || button("Uninstall"))
          throw Error(id+" offered automatic removal of an external installation");
        [...dialog.querySelectorAll("button")].find(b => b.textContent === "Got it").click();
        await until(() => !host.querySelector("dialog.native-agent-manual[open]") && button("Open"), id+" external installation retained");
      }
      for (const [id,label] of [["tiiny-meeting","TiinyMeeting"],["tiiny-studio","Tiiny Studio"],["craft-anything","Craft Anything"],["gauntlet","Gauntlet"]]) {
        inventory = [{catalogId:id,label,canUninstall:true}];
        root.render(h(Notifications,{key:id},sidebar,h(AgentStoreEntry,{api,entry,reducedMotion:true})));
        const card = await until(() => !host.querySelector(".agent-store-detail") &&
          host.querySelector('.agent-store-card[aria-label="' + label + '"]'), label + " listing");
        card.click();
        const installedRow = () => host.querySelector('[data-my-agent-id="' + id + '"]');
        await until(() => button("Open")?.dataset.linuxAgent === id && button("Uninstall") && installedRow(), label + " installed");
        inventory = [];
        window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
        await until(() => button("Get")?.dataset.linuxAgent === id && !installedRow(), label + " removed");
      }
      const goose = catalog.apps.find(app => app.name === "Goose");
      const pinned = goose.platforms.find(platform => platform.name === "linux-x86-64").version;
      let publication = catalog;
      const changing = {...api, agentCatalog:{...api.agentCatalog, read:async () => ({ok:true,value:publication})}};
      inventory = [{catalogId:"goose",label:"Goose",canUninstall:true}];
      root.render(h(Notifications,{key:"updated-goose"},sidebar,h(AgentStoreEntry,{api:changing,entry,
        detailIntent:{catalogId:goose.id,fromStore:true,revision:1}})));
      const retained = () => button("Open")?.dataset.linuxAgent === "goose" && button("Uninstall") &&
        host.querySelector('[data-my-agent-id="goose"]') && host.querySelector(".agent-store-installed-version")?.innerText.includes(pinned);
      await until(retained,"installed Goose detail");
      const newer = {...goose,description:"Updated publisher listing",integrationPlatforms:["linux-x86-64"],platforms:goose.platforms.map(p => ({...p,version:"v2.test"}))};
      publication = {...catalog,apps:catalog.apps.map(app => app === goose ? newer : app)};
      window.dispatchEvent(new Event("tiiny-linux:catalog-changed"));
      await until(() => host.querySelector(".agent-store-detail")?.innerText.includes(newer.description) && retained(),
        "updated listing with the installed Goose version and actions");
      const nativeGets = [];
      const nativeGoose = {id:goose.id,label:"Goose",kind:"desktop",availability:"available",canGet:true,canOpen:false,
        installed:{status:"absent"}};
      const renderGoose = native => root.render(h(Notifications,{key:"updated-goose"},sidebar,h(AgentStoreEntry,{
        api:changing,entry,native,detailIntent:{catalogId:goose.id,fromStore:true,revision:2},
      })));
      renderGoose({state:{snapshot:{scope:"1:1",entries:[nativeGoose],tasks:[]},pending:[]},
        controller:{get:id => nativeGets.push(id)}});
      await until(() => host.querySelector(".agent-store-latest-version")?.innerText.includes("v2.test") &&
        button("Get") && button("Open launcher copy") && button("Uninstall launcher copy"), "publisher release alongside installed Goose");
      if (button("Get").dataset.linuxAgent || button("Open launcher copy").dataset.action !== "run" ||
          button("Uninstall launcher copy").dataset.action !== "uninstall") throw Error("Wrong installer owns a Goose action");
      button("Get").click();
      if (nativeGets.join() !== goose.id) throw Error("Get did not reach the native package controller");
      renderGoose({state:{snapshot:{scope:"1:1",entries:[{...nativeGoose,canGet:false,installed:{status:"present"}}],
        tasks:[]},pending:[]},controller:{}});
      await until(() => button("Uninstall launcher copy")?.dataset.linuxAgent === "goose" && !button("Open launcher copy") &&
        !button("Get"), "installed launcher copy can be removed while native Open is unavailable");
      renderGoose({state:{snapshot:{scope:"1:1",entries:[{...nativeGoose,canGet:false}],
        tasks:[{agentId:goose.id,id:"previous-transfer",phase:"failed"}]},pending:[]},controller:{}});
      await until(() => retained() && !button("Get"), "failed historical transfer does not advertise an unavailable package");
      renderGoose(undefined);
      await until(retained, "saved Goose actions after native offer disappears");
      publication = {...catalog,apps:catalog.apps.filter(app => app !== goose)};
      window.dispatchEvent(new Event("tiiny-linux:catalog-changed"));
      await until(() => host.querySelector(".agent-store-detail")?.innerText.includes(goose.description) && retained(),
        "installed Goose still manageable after its listing was withdrawn");
      const heldGoose = {id:"paused-goose",linuxAgent:"goose",agentId:goose.id,phase:"paused",
        status:"Paused",progress:37,canResume:true,canCancel:true};
      window.dispatchEvent(new CustomEvent("tiiny-linux-downloads",{detail:{revision:100,tasks:[heldGoose]}}));
      inventory = [];
      window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
      const savedControl = action => host.querySelector('.agent-store-detail [data-linux-control="'+action+'"][data-linux-download-id="paused-goose"] button:not(:disabled)');
      await until(() => savedControl("resume") && savedControl("cancel") && !host.querySelector('[data-my-agent-id="goose"]') &&
        !button("Open") && !button("Get"), "withdrawn Goose transfer accessible without an installed copy");
      window.dispatchEvent(new CustomEvent("tiiny-linux-downloads",{detail:{revision:101,tasks:[]}}));
      await until(() => !savedControl("resume") && !host.querySelector('.agent-store-card[aria-label="Goose"]'),
        "withdrawn Goose gone after cancelling the saved transfer");
      const snapshots = await (await fetch("/local-downloads")).json();
      const stale = Promise.withResolvers();
      window.tiinyLinuxDownloads = () => stale.promise;
      let readSnapshot;
      window.tiinyLinuxDownloadRead = async (name,id) => {
        readSnapshot = await (await fetch("/mark-local-read?name=" + name + "&id=" + id,{method:"POST"})).json();
        window.dispatchEvent(new CustomEvent("tiiny-linux-downloads",{detail:readSnapshot}));
      };
      const active = {catalogId:"learnharness", label:"LearnHarness", installing:true, operationId:"first"};
      inventory = [active];
      window.tiinyLinuxInventory = async () => inventory;
      const viewed = [];
      const recent = h(FixtureDownloads, {state:{},controller:{},onViewAgent:id => viewed.push(id)});
      root.render(h(Notifications, {key:"local-downloads"}, sidebar, store, recent));
      let next = 0;
      const send = () => window.dispatchEvent(new CustomEvent("tiiny-linux-downloads", {detail:snapshots[next++]}));
      await until(() => button("Installing…"), "initial active installation");
      send();
      stale.resolve({revision:0,tasks:[]});
      await until(() => button("Checking catalog…") && host.querySelector('.agent-store-detail [data-action="cancel"]'), "cancellable catalog check");
      await new Promise(resolve => setTimeout(resolve, 450));
      const trigger = () => host.querySelector(".recent-downloads-trigger");
      trigger().click();
      const taskRow = id => document.querySelector('.recent-downloads-panel [data-native-agent-task="' + id + '"]');
      const current = await until(() => taskRow("first"), "local download in recent panel");
      if (!current.innerText.includes("Checking catalog…") || current.querySelector('button[data-kind="stop"]')?.disabled !== false)
        throw Error("Catalog check has no Stop control");
      send();
      await until(() => button("Waiting for another installation…") && current.innerText.includes("Waiting for another installation…") &&
        current.querySelector('button[data-kind="stop"]')?.disabled === false &&
        host.querySelector('.agent-store-detail [data-action="cancel"]')?.dataset.downloadId === "first", "queue controls");
      send();
      const detailControl = action => host.querySelector('.agent-store-detail [data-linux-control="'+action+'"] button:not(:disabled)');
      await until(() => detailControl("pause") && current.innerText.includes("25%"), "local download detail");
      const stop = current.querySelector('button[data-kind="stop"]');
      if (!current.innerText.includes("25%") || !stop || stop.disabled ||
          stop.closest("[data-linux-download-id]")?.dataset.linuxDownloadId !== "first" || row())
        throw Error("Local transfer controls or sidebar eligibility out of sync");
      const ring = action => current.querySelector('[data-linux-control="'+action+'"] button:not(:disabled)');
      if (detailControl("pause").closest("[data-linux-download-id]").dataset.linuxDownloadId !== "first" || !ring("pause")) throw Error("Missing transfer Pause control");
      ring("pause").click();
      send();
      await until(() => button("Pausing…") && !detailControl("pause") && !ring("pause"), "pause pending");
      send();
      await until(() => detailControl("resume") && ring("resume") && current.innerText.includes("Paused"), "pause confirmed in both views");
      send();
      await until(() => detailControl("resume") && ring("resume") && current.innerText.includes("Download interrupted") &&
        host.querySelector(".agent-store-detail")?.innerText.includes("Download interrupted"), "interrupted download offers Resume in both views");
      ring("resume").click();
      send();
      await until(() => button("Cancelling…") && !host.querySelector('.agent-store-detail [data-action="cancel"]') && taskRow("first")?.querySelector('button[data-kind="stop"]')?.disabled, "cancel accepted");
      send();
      inventory = [];
      window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
      await until(() => button("Get") && !trigger() && !row(), "cancelled transfer removed");
      send();
      await until(() => button("Retry")?.dataset.action === "install" &&
        host.querySelector(".native-agent-download-failure")?.textContent === "Download failed" && !row(), "failed download offers Retry on its detail page");
      await new Promise(resolve => setTimeout(resolve, 400));
      trigger().click();
      await until(() => taskRow("interrupted")?.innerText.includes("Download failed"), "same failure in Recent downloads");
      inventory = [{...active,operationId:"retry"}];
      window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
      send();
      await until(() => detailControl("pause") && detailControl("cancel")?.closest("[data-linux-download-id]").dataset.linuxDownloadId === "retry", "retry transfer");
      if (host.querySelector(".native-agent-download-failure") || taskRow("interrupted")) throw Error("Retry kept the previous failure");
      send();
      await until(() => button("Verifying…") && !host.querySelector('.agent-store-detail [data-action="cancel"]'), "verification retires cancellation");
      send();
      inventory = [{catalogId:"learnharness", label:"LearnHarness", canUninstall:true}];
      window.dispatchEvent(new Event("tiiny-linux-inventory-changed"));
      await until(() => button("Open") && row(), "completion publishes sidebar entry");
      await new Promise(resolve => setTimeout(resolve, 400));
      if (trigger().getAttribute("aria-expanded") !== "true") trigger().click();
      await until(() => taskRow("retry")?.innerText.includes("Installed"), "completed recent download");
      taskRow("retry").querySelector(".recent-download-jump").click();
      if (viewed[0] !== "LearnHarness") throw Error("Downloads row opened the wrong agent");
      if (taskRow("first")) throw Error("Previous transfer survived retry");
      await until(() => readSnapshot?.tasks.some(task => task.id === "retry" && !task.unread), "desktop recorded the viewed installation");
      window.tiinyLinuxDownloads = async () => readSnapshot;
      root.render(h(Notifications,{key:"reopen-downloads"},h("div",{id:"reopened-downloads"},recent)));
      await until(() => host.querySelector("#reopened-downloads .recent-downloads-trigger")?.getAttribute("aria-expanded") === "false","reopened Downloads");
      if (trigger().querySelector(".recent-downloads-dot")) throw Error("Viewed download became unread after reopening the workspace");
      window.tiinyLinuxDownloads = async () => ({revision:0,tasks:[]});
      const music = "wa-tiinymusic";
      const commands = [];
      const attempt = {catalogId:music, createdAt:1000, version:"latest", phase:"downloading", percent:0, controllable:false};
      const failures = new Map([[attempt.createdAt,"cloud-unavailable"],[1001,"device-unreachable"],[1002,"proxy-busy"]]);
      window.tiinyLinuxDownloadFailure = (id, started) => id === music && failures.get(started);
      const renderMusic = task => root.render(h(Notifications, {key:"music"}, h(AgentStoreEntry, {
        api, entry, detailIntent:{catalogId:music,fromStore:true,revision:31}, reducedMotion:true,
        downloads:{snapshot:{tasks:[task]},pending:new Map(),command:(id,action)=>commands.push([id,action])},
      })));
      renderMusic(attempt);
      const operation = () => host.querySelector(".agent-store-detail .web-agent-operation");
      await until(() => operation()?.innerText.includes("Requesting download"), "unconfirmed TiinyMusic request");
      if (operation().innerText.includes("0%")) throw Error("Showed transfer progress before the device acknowledged Get");
      const checking = {...attempt, phase:"checking"};
      renderMusic(checking);
      await until(() => operation()?.innerText.includes("Checking download on device"), "reconcile a timed-out TiinyMusic Get");
      if (button("Get") || operation().innerText.includes("0%") || !downloadSubtitle(checking).includes("Checking download")) {
        throw Error("An unconfirmed download offered a retry or displayed fabricated progress");
      }
      const polledMusic = {...attempt, ...await (await fetch("/music-progress")).json(), controllable:true};
      renderMusic(polledMusic);
      await until(() => !!operation()?.querySelector("button"), "restore controls after the device confirms transfer progress");
      if (polledMusic.percent !== 42 || downloadSubtitle(polledMusic) !== "84 B / 200 B") {
        throw Error("TiinySound progress and the Downloads byte counts disagree");
      }
      const failed = {...attempt,phase:"failed",transferFailure:"download-failed"};
      renderMusic(failed);
      if (!downloadSubtitle(failed).includes("unavailable to this device") ||
          downloadSubtitle({...failed, createdAt:999}).includes("unavailable to this device")) {
        throw Error("Download panel attributed a cloud failure to the wrong attempt");
      }
      await until(() => operation()?.innerText.includes("unavailable to this device") && button("Get"), "TiinyMusic cloud error and retry");
      const disconnected = {...failed, createdAt:1001};
      renderMusic(disconnected);
      await until(() => operation()?.innerText.includes("Reconnect your Tiiny") && button("Get"), "device connection error and retry");
      if (!downloadSubtitle(disconnected).includes("could not be sent")) throw Error("Missing device error in Recent downloads");
      const busy = {...failed,createdAt:1002};
      renderMusic(busy);
      await until(() => operation()?.innerText.includes("Tiiny PC Service is busy") && button("Get"), "busy service allows retry");
      if (!downloadSubtitle(busy).includes("Try Get again")) throw Error("Missing retry guidance in Recent downloads");
      button("Get").click();
      if (commands.length !== 1 || commands[0][0] !== music || commands[0][1] !== "get") throw Error("TiinyMusic retry failed");
      const {useDeviceDownloads, DeviceDownloadFeedback} = await import("/" + assets.index);
      const workspaceCurrent = () => true;
      let publish, preflight;
      let browserIcon = "chrome";
      const musicApi = {...api,webAgentDownloads:{browserIcon:async()=>({ok:true,value:browserIcon})}};
      const transport = {onChanged:callback=>{publish=callback;return ()=>{}},
        read:async()=>({ok:true,value:{...entry,tasks:[],revision:1}}),command:async()=>({ok:false,error:preflight})};
      function MusicWithFeedback() {
        const downloads = useDeviceDownloads(transport,entry,workspaceCurrent);
        return h("div",{"data-preflight":downloads?.snapshot && preflight,"data-feedback":downloads?.feedback?.kind},h(DeviceDownloadFeedback,{agents:downloads,isCurrent:workspaceCurrent}),
          h(AgentStoreEntry,{api:musicApi,entry,detailIntent:{catalogId:music,fromStore:true,revision:40},downloads,reducedMotion:true}),
          h(FixtureDownloads,{state:{},controller:{},agents:downloads}));
      }
      for (const [error,message,confirmation] of [
        ["unavailable","Couldn’t check which agents are installed",{phase:"paused"}],
        ["service-unavailable","Couldn’t check the agent catalog",{phase:"pausing"}],
        ["not-found","no longer offers this download",{phase:"resuming"}],
        ["outcome-unknown","hasn’t confirmed this request",{phase:"downloading",downloadedBytes:8192}],
      ]) {
        preflight = error;
        root.render(h(Notifications,{key:error},h(MusicWithFeedback)));
        const get = await until(() => host.querySelector('[data-preflight="'+error+'"]') && button("Get") && !button("Get").disabled && button("Get"), "TiinySound Get after "+error);
        get.click();
        await until(() => document.body.innerText.includes(message), "preflight notification for "+error);
        publish({...entry,revision:2,tasks:[attempt]});
        await until(() => document.body.innerText.includes("Requesting download") && host.querySelector("[data-feedback]"),
          "an unconfirmed Get retains its notification");
        publish({...entry,revision:3,tasks:[{...attempt,...confirmation,version:"v1.1.6"}]});
        await until(() => !button("Get") && !host.querySelector("[data-feedback]") && !document.body.innerText.includes(message),
          "device-confirmed TiinySound transfer clears the earlier "+error+" notification");
        publish({...entry,revision:4,tasks:[{...attempt,phase:"installed",version:"v1.1.6",running:true,instanceRevision:1}]});
        await until(() => button("Open") && !document.body.innerText.includes(message),
          "installed TiinySound clears the earlier "+error+" notification");
      }
      publish({...entry,revision:5,tasks:[{...failed,label:"TiinySound"}]});
      await until(() => document.body.innerText.includes("TiinySound: The Tiiny download service is unavailable"),
        "cloud failure notification agrees with TiinySound detail");
      publish({...entry,revision:6,tasks:[{...attempt,createdAt:2000,version:"v1.1.6",phase:"paused",updating:true,percent:37,controllable:true}]});
      await until(() => !button("Get") && !host.querySelector("[data-feedback]") && !document.body.innerText.includes("unavailable to this device"),
        "TiinySound's confirmed paused transfer replaces the failure notice");
      const transfer = {...attempt,label:"TiinySound",createdAt:Date.now()};
      publish({...entry,revision:7,tasks:[{...transfer,phase:"failed",transferFailure:"download-failed"}]});
      await until(() => host.querySelector('[data-feedback="download-failed"]') && trigger(), "failed TiinySound in Downloads");
      trigger().click();
      const musicRow = () => document.querySelector('.recent-downloads-panel [data-download-target="wa-tiinymusic"]');
      await until(() => musicRow()?.dataset.phase === "failed", "failed TiinySound row");
      publish({...entry,revision:8,tasks:[{...transfer,phase:"installing"}]});
      await until(() => musicRow()?.dataset.phase === "installing" && !host.querySelector("[data-feedback]") &&
        !/download failed/i.test(document.body.innerText), "installation clears TiinySound failure across Store and Downloads");
      publish({...entry,revision:9,tasks:[{...transfer,phase:"installed",running:true,version:"v1.1.6",instanceRevision:1}]});
      await until(() => button("Open") && musicRow()?.dataset.phase === "installed", "installed TiinySound in Store and Downloads");
      await until(() => button("Open")?.querySelector("svg.web-agent-open-browser-icon"),"Chrome browser on the Open button");
      browserIcon = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aJ1sAAAAASUVORK5CYII=";
      window.dispatchEvent(new Event("focus"));
      await until(() => button("Open")?.querySelector("img.web-agent-open-browser-icon")?.naturalWidth,"changed desktop browser on the TiinySound Open button");
      const update={...transfer,updating:true,version:"v1.1.7",createdAt:transfer.createdAt+1000};
      publish({...entry,revision:10,tasks:[{...update,phase:"checking"}]});
      await until(() => musicRow()?.innerText.includes("Checking update on device") && operation()?.innerText.includes("Checking update on device"),
        "the Store detail and Recent Downloads follow the update after the stream closes");
      if (button("Get") || button("Open") && !button("Open").disabled || document.body.innerText.includes("Download failed"))
        throw Error("A pending device update has unexpected controls: "+operation()?.innerText);
      publish({...entry,revision:11,tasks:[{...update,phase:"installing"}]});
      await until(() => musicRow()?.dataset.phase==="installing","the pending update reached installation");
      publish({...entry,revision:12,tasks:[{...transfer,phase:"installed",running:true,version:"v1.1.6",availableVersion:"v1.1.7",instanceRevision:2}]});
      await until(() => musicRow()?.dataset.phase==="installed" && button("Open") && !button("Open").disabled &&
        operation()?.querySelector(".web-agent-update-banner")?.textContent.includes(update.version),
        "a rollback in Downloads restores Open for the installed TiinySound");
      for (const lostReply of ["timeout","exception","exception-before-inventory"]) {
        preflight = lostReply;
        const reply = Promise.withResolvers();
        let requested = false;
        transport.command = () => { requested = true; return reply.promise; };
        root.render(h(Notifications,{key:lostReply},h(MusicWithFeedback)));
        const get = await until(() => host.querySelector('[data-preflight="'+lostReply+'"]') && button("Get"), "fresh TiinySound page");
        get.click();
        await until(() => requested, "Get submitted");
        const installedMusic = {...attempt,phase:"installed",version:"v1.1.6",running:true,instanceRevision:1};
        const other = {...installedMusic,catalogId:"wa-tiinyvisuals"};
        if (lostReply !== "exception-before-inventory") publish({...entry,revision:2,tasks:[installedMusic]});
        if (lostReply === "timeout") reply.resolve({ok:false,error:"outcome-unknown"});
        else reply.reject(new Error("IPC closed"));
        if (lostReply === "exception-before-inventory") {
          publish({...entry,revision:2,tasks:[other]});
          await until(() => document.body.innerText.includes("hasn’t confirmed this request"), "missing reply still visible for TiinySound");
          publish({...entry,revision:3,tasks:[other,installedMusic]});
        }
        await until(() => button("Open") && !button("Open").disabled, "installed TiinySound can open");
        // The notification host animates dismissal after the detail button changes.
        if (lostReply === "exception-before-inventory") {
          for (let i=0; i<12 && document.body.innerText.includes("hasn’t confirmed"); i++) await new Promise(resolve=>setTimeout(resolve,30));
        }
        if (/hasn’t confirmed|download failed/i.test(document.body.innerText)) throw Error("Stale Get error after device confirmed installation: "+lostReply);
      }
      const {WorkspaceDashboardView} = await import("/" + assets.dashboard);
      const usage = Promise.withResolvers();
      let weekStart;
      const weekReads = [];
      const ready = {status:"ready",acceptedAt:Date.now()};
      const dashboardApi = {getDashboard:(date,refresh) => {
        weekStart = date;
        weekReads.push({date,refresh});
        return refresh ? Promise.resolve({ok:true,value:{weekStart,week:[],agents:[],sections:{week:ready,agents:ready}}}) : usage.promise;
      }};
      root.render(h(Notifications,{key:"dashboard"},h(WorkspaceDashboardView,{api:dashboardApi})));
      await until(() => weekStart && host.querySelector(".dashboard-usage-loading"), "Dashboard pending statistics");
      usage.resolve({ok:true,value:{weekStart,week:[],agents:[],sections:{week:ready,agents:{status:"failed"}}}});
      await until(() => host.querySelector('.dashboard-weekly-card[data-state="empty"]') &&
        host.querySelector('.dashboard-agent-card[data-state="failed"]'), "Dashboard partial statistics");
      host.querySelector(".dashboard-refresh").click();
      await until(() => host.querySelector('.dashboard-agent-card[data-state="empty"]'), "Dashboard refresh recovered");
      const currentWeek = weekStart;
      host.querySelector(".dashboard-controls button").click();
      await until(() => weekStart !== currentWeek, "Dashboard previous week");
      host.querySelectorAll(".dashboard-controls button")[1].click();
      await until(() => weekStart === currentWeek, "Dashboard current week");
      if (weekReads.map(read=>read.refresh).join(",") !== "false,true,false,false")
        throw Error("Dashboard navigation forced a statistics refresh");
      const requests = [], cancelled = [];
      let warm = true;
      const delayed = {
        getDashboard(date,refresh,token) {
          if (warm) {
            warm = false;
            return Promise.resolve({ok:true,value:{weekStart:date,week:[],agents:[],sections:{week:ready,agents:ready}}});
          }
          const result = Promise.withResolvers(), settled = Promise.withResolvers();
          requests.push({date,refresh,token,result,settled});
          return result.promise;
        },
        waitDashboardSettlement:token => requests.find(read => read.token === token)?.settled.promise ?? Promise.resolve(),
        cancelDashboard:async token => { cancelled.push(token); },
      };
      root.render(h(Notifications,{key:"dashboard-delayed"},h(WorkspaceDashboardView,{api:delayed})));
      const weekCard = () => host.querySelector(".dashboard-weekly-card");
      const previous = () => host.querySelector(".dashboard-controls button").click();
      await until(() => weekCard()?.dataset.state === "empty" && !warm, "Dashboard ready before refresh");
      host.querySelector(".dashboard-refresh").click();
      await until(() => requests.length === 1, "current week's slow refresh");
      previous();
      await until(() => requests.length === 2 && cancelled.includes(requests[0].token), "previous week starts while the abandoned read settles");
      previous();
      previous();
      const selectedWeek = await until(() => weekCard().dataset.week < requests[1].date && weekCard().dataset.week, "newest week selected");
      if (requests.length !== 2) throw Error("Rapid week changes started extra reads");
      const finishWeek = (read,sections) => {
        read.result.resolve({ok:true,value:{weekStart:read.date,week:[],agents:[],sections}});
        read.settled.resolve();
      };
      finishWeek(requests[0],{week:ready,agents:ready});
      await until(() => requests.length === 3 && requests[2].date === selectedWeek, "latest selected week starts when one read settles");
      finishWeek(requests[2],{week:ready,agents:ready});
      await until(() => weekCard().dataset.state === "empty" && weekCard().dataset.week === selectedWeek, "new week displays before older results");
      finishWeek(requests[1],{week:{status:"failed"},agents:{status:"failed"}});
      await new Promise(resolve => setTimeout(resolve,30));
      if (requests.length !== 3 || weekCard().dataset.week !== selectedWeek || weekCard().dataset.state !== "empty")
        throw Error("An abandoned Dashboard request replaced the selected week");
      root.render(h(Notifications,{key:"dashboard-retry"},h(WorkspaceDashboardView,{api:delayed})));
      await until(() => requests.length === 4, "Dashboard starts its initial read");
      const initial = requests[3];
      const refreshButton = host.querySelector(".dashboard-refresh");
      refreshButton.click();
      refreshButton.click();
      await until(() => requests.length === 5, "Refresh retries a pending initial read");
      if (initial.refresh || !requests[4].refresh || requests[4].date !== initial.date || !cancelled.includes(initial.token))
        throw Error("Refresh did not replace the pending read for the displayed week");
      finishWeek(requests[4],{week:ready,agents:ready});
      await until(() => weekCard()?.dataset.state === "empty", "retried statistics arrive before the original request settles");
      finishWeek(initial,{week:{status:"failed"},agents:{status:"failed"}});
      await new Promise(resolve => setTimeout(resolve,30));
      if (requests.length !== 5 || weekCard().dataset.state !== "empty")
        throw Error("Repeated Refresh queued extra work or applied the abandoned result");
    }
    root.unmount();
    outlet.textContent = JSON.stringify({checks, cardOrder});
  } catch (error) { outlet.textContent = JSON.stringify({error:error.message}); }
}

async function exerciseDownloadRestart(stage, assets, fixture) {
  const out = document.querySelector("#result");
  try {
    const [{FixtureDownloads}, {tn:dom,d:Notifications}, {n:react}] = await Promise.all([
      import("/" + assets.index),import("/" + assets.styles),import("/" + assets.react)]);
    const root = dom().createRoot(document.querySelector("#fixture"));
    const h = react().createElement;
    const deviceId = "TNYM000000000000000";
    const records = () => JSON.parse(localStorage.getItem("tiiny-recent-downloads-v1:"+deviceId))?.linux;
    const until = async (read,label) => {
      for (let i=0;i<120;i++) {
        if (read()) return;
        await new Promise(resolve=>setTimeout(resolve,25));
      }
      throw Error("Timed out waiting for "+label+" during "+stage);
    };
    window.tiinyLinuxDownloads = async () => fixture.downloads;
    window.tiinyLinuxInventory = async () => fixture.inventory;
    const viewed = [];
    root.render(h(Notifications,null,h(FixtureDownloads,{state:{},controller:{},history:{active:true,deviceId,scope:"1:1"},
      onViewAgent:id=>viewed.push(id)})));
    if (stage === "save") {
      await until(()=>records()?.length === 3 && document.querySelector(".recent-downloads-dot"),"unread history");
    } else if (stage === "restore") {
      await until(()=>records()?.length === 1 && document.querySelector(".recent-downloads-dot"),"matching installation");
      if (records()[0].id !== "learnharness") throw Error("Restored an obsolete installation");
      await new Promise(resolve=>setTimeout(resolve,400));
      document.querySelector(".recent-downloads-trigger").click();
      await until(()=>document.querySelector(".recent-downloads-panel") && records()?.length === 0,"read receipt");
      const rows = document.querySelectorAll(".recent-downloads-panel [data-native-agent-task]");
      if (rows.length !== 1 || !rows[0].innerText.includes("LearnHarness")) throw Error("Incorrect restored Downloads rows");
      rows[0].querySelector(".recent-download-jump").click();
      if (viewed.join() !== "learnharness") throw Error("Restored agent detail could not open");
    } else {
      await until(()=>Array.isArray(records()),"history read");
      if (records().length || document.querySelector(".recent-downloads-trigger")) throw Error("Viewed completion survived restart");
    }
    root.unmount();
    out.textContent = "ok";
  } catch (error) { out.textContent = error.message; }
}

test("shipped Store model warnings, sidebar inventory recovery and TiinyMusic retry", async t => {
  const asar = process.env.TIINY_TEST_ASAR || path.join(os.homedir(), ".local/share/tiinyos/app/1.1.5/app.asar");
  if (!process.env.TIINY_TEST_ASAR && !fs.existsSync(asar)) return t.skip("Requires the TiinyOS 1.1.5 desktop package");
  const browser = process.env.CHROMIUM || "chromium";
  try { await run(browser, ["--version"]); } catch (error) {
    if (error.code === "ENOENT") return t.skip("Requires Chromium");
    throw error;
  }
  const bytes = fs.readFileSync(asar);
  const header = JSON.parse(bytes.toString("utf8", 16, 16 + bytes.readUInt32LE(12)));
  function content(file) {
    const start = 8 + bytes.readUInt32LE(4) + Number(file.offset);
    return bytes.subarray(start, start + file.size);
  }
  const dist = header.files.dist.files;
  const main = content(dist.main.files["index.js"]).toString();
  const adaptedMain = adaptWebDownloads(main);
  const progress = new Function(adaptedMain.slice(adaptedMain.indexOf("function record$10(value)"),
    adaptedMain.indexOf("function pauseStreamResult(row)")) + ";return progress;")();
  const parse = new Function(main.slice(main.indexOf("function nativeAgentCatalogIdentity(value)"),
    main.indexOf("// ../../packages/platform/src/index.ts")) + ";return parseAgentCatalog;")();
  const catalog = parse(require("../pcsvr/store-catalog.json"));
  const {stdout:published} = await run("go", ["run", ".", "-print-store-catalog"], {cwd:path.join(__dirname, "../pcsvr")});
  const linuxRaw = JSON.parse(published);
  const linuxCatalog = parse(linuxRaw);
  const files = dist.renderer.files.assets.files;
  function chunk(stem, candidates = Object.keys(files)) {
    const name = bundleAsset(candidates, stem);
    assert.ok(name, "Missing or ambiguous bundle asset " + stem);
    return name;
  }
  const index = chunk("index");
  const styles = Object.keys(files).filter(name => /^styles-.*\.js$/.test(name) && / as tn\b/.test(content(files[name]).toString()));
  const names = {index, store:chunk("agent-store-entry"),
    dashboard:chunk("workspace-dashboard-view"), artwork:chunk("agent-artwork-source"),
    styles:chunk("styles", styles), react:chunk("jsx-runtime")};
  const artworkAsset = names.artwork;
  const linuxArtwork = adaptCatalogController(adaptStoreArtwork(content(files[artworkAsset]).toString(), linuxRaw));
  const linuxStore = adaptStore(content(files[names.store]).toString(), getReleases(linuxCatalog.apps), linuxCatalog.promotions) + "\nexport {Ue as FixturePromotions,LinuxStoreIcon,linuxPromotions,wt as previewSource};";
  const sidebarSource = adaptSidebar(content(files[names.index]).toString(), linuxRaw);
  const selection = sidebarSource.match(/let nn=(g===`agent-store`&&en[^;]+),rn=g===`agent-store`&&!nn;return/)[1];
  const linuxSidebar = sidebarSource + "\nexport function selectedAgent($t,en,g){return " + selection + "}\nexport {dD as FixtureSidebar,_D as projectSidebar,tD as FixtureDownloads,eD as downloadSubtitle,tE as useDeviceDownloads,iD as DeviceDownloadFeedback};";
  const snapshots = [];
  const transfers = createLinuxDownloads(snapshot => snapshots.push(snapshot));
  const job = {id:"first",createdAt:1,transfer:{cancellable:true}};
  transfers.update("learnharness",job,"Checking catalog…","preparing");
  transfers.update("learnharness",job,"Waiting for another installation…","queued");
  transfers.update("learnharness",job,"Downloading 25%","downloading",25);
  job.transfer.cancellable = false;
  transfers.update("learnharness",job,"Pausing…","pausing",25);
  transfers.update("learnharness",job,"Paused","paused",25);
  transfers.update("learnharness",job,"Download interrupted","paused",25);
  transfers.update("learnharness",job,"Cancelling…","cancelling");
  transfers.remove("learnharness");
  transfers.update("learnharness",{id:"interrupted",createdAt:2},"Download failed","failed");
  const retry = {id:"retry",createdAt:2,transfer:{cancellable:true}};
  transfers.update("learnharness",retry,"Downloading 50%","downloading",50);
  retry.transfer.cancellable = false;
  transfers.update("learnharness",retry,"Verifying…","verifying");
  transfers.update("learnharness",retry,"Installed","ready");
  const unreadRevision = transfers.snapshot().revision;
  transfers.markRead("learnharness","first");
  transfers.markRead("pi","retry");
  assert.equal(transfers.snapshot().revision,unreadRevision);
  assert.equal(transfers.get("learnharness").unread,true);
  const finished = new Map(["darwin","win32","linux"].map(platform => [platform, Promise.withResolvers()]));
  let restartFixture;
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, "http://localhost");
    const file = url.pathname.slice(1);
    const platform = url.searchParams.get("platform");
    // Keep --dump-dom waiting for the renderer and image decoder to finish.
    if (finished.has(platform) && file === "wait") {
      finished.get(platform).promise.then(() => res.writeHead(204).end());
      return;
    }
    if (finished.has(platform) && file === "finished") {
      finished.get(platform).resolve();
      return res.writeHead(204).end();
    }
    const image = bundledAssetPath(url.pathname);
    if (image && fs.existsSync(image)) {
      res.setHeader("Content-Type",image.endsWith(".webp") ? "image/webp" : "image/png");
      return res.end(fs.readFileSync(image));
    }
    if (file === "history") {
      const stage = url.searchParams.get("stage");
      res.setHeader("Content-Type","text/html");
      return res.end('<div id="root"></div><div id="fixture"></div><pre id="result"></pre><img hidden src="/wait?platform='+stage+'"><script type="module">('+
        exerciseDownloadRestart.toString()+')('+JSON.stringify(stage)+','+JSON.stringify(names)+','+JSON.stringify(restartFixture)+
        ').finally(()=>fetch("/finished?platform='+stage+'"))</script>');
    }
    if (!file && ["linux","darwin","win32"].includes(platform)) {
      res.setHeader("Content-Type", "text/html; charset=utf-8");
      return res.end('<div id="root"></div><div id="fixture"></div><pre id="result"></pre><img hidden src="/wait?platform=' +
        platform + '"><script type="module">(' + exerciseStore.toString() + ")(" + JSON.stringify(platform) + "," +
        JSON.stringify(names) + ').finally(() => fetch("/finished?platform=' + platform + '"))</script>');
    }
    const linux = req.headers["user-agent"] === "TiinyLinuxFixture";
    if (file === artworkAsset && linux) {
      res.setHeader("Content-Type","text/javascript");
      return res.end(linuxArtwork);
    }
    if (file === names.dashboard && linux) {
      res.setHeader("Content-Type","text/javascript");
      return res.end(require("../linux/workspace-reads").adaptDashboardNavigation(content(files[file]).toString()));
    }
    if (file === "local-downloads" && linux) return res.end(JSON.stringify(snapshots));
    if (file === "music-progress" && linux) return res.end(JSON.stringify(progress({total_bytes:1000, data:{downloaded_bytes:84,total_bytes:200}})));
    if (file === "mark-local-read" && linux && req.method === "POST") {
      transfers.markRead(url.searchParams.get("name"),url.searchParams.get("id"));
      return res.end(JSON.stringify(transfers.snapshot()));
    }
    if (file === "catalog") return res.end(JSON.stringify(linux ? linuxCatalog : catalog));
    if (file === "linux-store.js" || Object.hasOwn(files,file)) {
      res.setHeader("Content-Type", file.endsWith(".js") ? "text/javascript" : file.endsWith(".svg") ? "image/svg+xml" : "application/octet-stream");
      // Only the Linux browser receives the sidebar adapter.
      return res.end(file === "linux-store.js" ? linuxStore : file === names.index && linux ? linuxSidebar : content(files[file]));
    }
    res.writeHead(404).end();
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  t.after(() => new Promise(resolve => server.close(resolve)));
  const temp = fs.mkdtempSync(path.join(os.tmpdir(),"tiiny-store-renderer-"));
  t.after(() => fs.rmSync(temp, {recursive:true, force:true}));
  const extensions = new Set(catalog.apps.filter(row => row.platforms.every(target => target.name === "extension")).map(row => row.id));
  const runs = await Promise.allSettled(["darwin","win32","linux"].map(async platform => {
    const {stdout} = await run(browser, ["--headless", "--disable-gpu", "--no-sandbox", "--disable-dev-shm-usage",
      "--user-agent=" + (platform === "linux" ? "TiinyLinuxFixture" : "TiinyDesktopFixture"),
      "--user-data-dir=" + path.join(temp,platform), "--dump-dom",
      "http://127.0.0.1:" + server.address().port + "/?platform=" + platform], {timeout:60000, maxBuffer:16 << 20});
    const text = stdout.match(/<pre id="result">(.*?)<\/pre>/s)?.[1];
    assert.ok(text, platform + " renderer failed to report");
    const result = JSON.parse(text);
    assert.equal(result.error, undefined, platform + ": " + result.error);
    assert.equal(result.checks.length, catalog.apps.filter(row => row.modelTypes?.length &&
      (platform !== "linux" || !extensions.has(row.id))).length * 4);
    return result;
  }));
  const results = runs.map(run => {
    if (run.status === "rejected") throw run.reason;
    return run.value;
  });
  // Linux lists its own desktop edition of Tiiny Studio beside the publisher's web edition.
  const linuxOrder = results[2].cardOrder.filter(name => name !== "Tiiny Studio").map(name => name.replace("Tiiny Studio (Web)","Tiiny Studio"));
  for (const desktop of results.slice(0, 2)) {
    assert.deepEqual(results[2].checks, desktop.checks.filter(([id]) => !extensions.has(id)));
    assert.deepEqual(linuxOrder.filter(name => desktop.cardOrder.includes(name)),
      desktop.cardOrder.filter(name => !catalog.apps.some(row => row.name === name && extensions.has(row.id))));
  }
  const catalogIds = ["learnharness","craft-anything","pi"];
  const inventory = catalogIds.map((id,i)=>({linuxAgent:id,catalogId:id,label:["LearnHarness","Craft Anything","Pi"][i],installIdentity:"1.2."+i}));
  const completed = createLinuxDownloads(()=>{});
  for (const row of inventory) completed.update(row.linuxAgent,{id:"transfer-"+row.linuxAgent,createdAt:Date.now(),
    installIdentity:row.installIdentity,deviceId:"TNYM000000000000000"},"Installed","ready");
  completed.update("zcode",{id:"other",createdAt:Date.now(),installIdentity:"4.2.1",deviceId:"another-device"},"Installed","ready");
  for (const stage of ["save","restore","viewed"]) {
    finished.set(stage,Promise.withResolvers());
    restartFixture = stage === "save" ? {inventory:[...inventory,{linuxAgent:"zcode",installIdentity:"4.2.1"}],downloads:completed.snapshot()} :
      {inventory:[inventory[0],{...inventory[1],installIdentity:"replacement"}],downloads:{revision:0,tasks:[]}};
    const {stdout} = await run(browser,["--headless","--disable-gpu","--no-sandbox","--disable-dev-shm-usage",
      "--user-agent=TiinyLinuxFixture","--user-data-dir="+path.join(temp,"restart"),"--dump-dom",
      "http://127.0.0.1:"+server.address().port+"/history?stage="+stage],{timeout:15000,maxBuffer:2<<20});
    assert.equal(stdout.match(/<pre id="result">(.*?)<\/pre>/s)?.[1],"ok", stage+" unread download history");
  }
  t.diagnostic(results[2].checks.length + " model-state checks per platform");
});
