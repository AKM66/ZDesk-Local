"""Discover reversible navigation tools from the current Windows control tree."""
import screen_local as screen


def login_scene(rows):
    """Return observed session evidence or one unambiguous login-page control."""
    def norm(t):return "".join(t.get("text","").casefold().split())
    trusted=[r for r in rows if screen.trustworthy_observation(r)]
    labels={norm(r) for r in trusted}
    success={"已登录","登录成功","signedin","loggedin","退出登录","signout","logout"}
    entries={"登录","登陆","进入微信","login","signin","一键登录","登录默认账号","使用当前账号登录"}
    candidates=[r for r in rows if norm(r) in entries]
    if labels & {"验证码","扫描二维码","扫码登录","verificationcode","captcha","密码","password","选择账号","选择帐号","chooseanaccount"}:
        return "identity",None
    if not candidates:
        proof=next((norm(r) for r in trusted if norm(r) in success),None)
        return ("ready",proof) if proof else ("unknown",None)
    hit=screen.unique_observed_control(candidates)
    if hit and (hit.get("role")=="Button" and hit.get("source")=="uia" or
                hit.get("source")=="ocr" and labels & {"切换账号","切换帐号","switchaccount"}):
        return "login",hit
    return "unknown",None


def named_item(rows, name):
    """Resolve a literal list entry, without binding the caller to its position."""
    label=name.strip().casefold()
    matches=[row for row in rows if row.get("text","").strip().casefold()==label]
    item=screen.unique_observed_control(matches)
    if (item and item.get("role") in ("ListItem","TreeItem","DataItem")
            and item.get("label_origin")=="name" and item.get("runtime_id")
            and item.get("native_name","").strip().casefold()==label
            and item.get("process_id")):
        return item
    return None


def navigation_options(rows, trace, unsafe):
    """Advertise only verifiable tab selection and tree expansion to the planner."""
    visited=[step["native_state_before"] for step in trace if step.get("exploration") and step.get("native_state_before")]
    if len(visited)>=4:
        return {}
    options={}
    for row in rows:
        role=row.get("role")
        if role=="TabItem":
            operation,initial,desired="select",False,True
        elif role=="TreeItem":
            operation,initial,desired="expand","Collapsed","Expanded"
        else:
            continue
        if screen.state_value(row,operation)!=initial or not screen.trustworthy_observation(row):
            continue
        if any(unsafe(row.get(key,"")) for key in ("text","automation_id","class_name")):
            continue
        if any(screen.same_native_identity(row,previous) for previous in visited):
            continue
        if any(other is not row and (other.get("text")==row["text"] and not screen.same_observed_control(row,other)
               or unsafe(other.get("text","")) and screen.overlapping_rect(row["rect"],other["rect"])) for other in rows):
            continue
        options[row["id"]]=dict(action="native_state",target=row["id"],evidence=row,
                                state_op=operation,desired_state=desired,exploration=True,
                                reason="查找目标：打开当前可核验的导航入口")
    return options


def default_account_scene(rows):
    """An ordinary sign-in button alone is not permission or proof of a
    saved default account. Accept only an explicit default-account affordance
    or a single enter/login action alongside an actual switch-account control.
    """
    mode,hit=login_scene(rows)
    labels={screen.canonical(r.get("text","")) for r in rows if screen.trustworthy_observation(r)}
    switches={"切换账号","切换帐号","切换账户","switchaccount","switchaccounts"}
    explicit={"一键登录","登录默认账号","使用当前账号登录","使用当前账户登录","继续使用当前账号"}
    challenge={"验证码","扫描二维码","扫码登录","verificationcode","captcha","选择账号","选择帐号","chooseanaccount","手机确认"}
    if mode=="identity":
        if labels & challenge or labels & {"登录","登陆","login","signin","进入微信"}:return "identity",None
        return "unknown",None
    if mode=="login" and hit and (screen.canonical(hit.get("text","")) in explicit or labels & switches):
        return mode,hit
    if mode=="ready":return mode,hit
    # Other native apps can expose "进入" or "继续" rather than "登录".
    # It is only eligible with the current-account evidence in the same view.
    if labels & switches or labels & explicit:
        candidates=[r for r in rows if screen.trustworthy_observation(r) and
                    (screen.canonical(r.get("text","")) in explicit or
                     labels & switches and screen.canonical(r.get("text","")) in
                        {"进入","继续","continue","enter","进入应用","进入主界面"}) and
                    (r.get("source")=="ocr" or r.get("source")=="uia" and r.get("role")=="Button")]
        candidate=screen.unique_observed_control(candidates)
        if candidate:return "login",candidate
    return "unknown",None


def enter_default_account(desk,refresh=None,progress=lambda text:None,timeout=15):
    """One authorized native default-account click, grounded in two frames.
    The caller binds the actual installation identity and handles replacement
    windows. No account switching, credential input, QR/captcha or retries.
    """
    import time
    from desktop_control_local import ControlBlocked,Reobserve
    def read():
        obs=desk.observe()
        rows,_,_=screen.inspect_frame(obs.hwnd,obs.frame,obs.box,deep=False)
        if not desk.guard(obs):raise Reobserve("默认账号观察已失效")
        return obs,rows,default_account_scene(rows)
    def stable_read():
        # Startup splash windows may be replaced during OCR. Only retry the
        # read; the actual login dispatch remains outside this retry loop.
        for attempt in range(3):
            try:return read()
            except Reobserve:
                if attempt==2 or desk.stop():raise
                if refresh:refresh()
        raise Reobserve("窗口观察已失效")
    first,rows,(mode,hit)=stable_read()
    if mode=="identity":raise ControlBlocked("需要本人处理登录验证；不会输入密码、验证码或切换账号")
    if mode!="login":return mode
    second,rows,(mode2,hit2)=stable_read()
    if (mode2!="login" or not hit2 or first.identity!=second.identity or
            screen.canonical(hit["text"])!=screen.canonical(hit2["text"])
            or not screen.same_observed_control(hit,hit2)):
        raise Reobserve("默认账号入口两次观察不一致")
    progress("已独立核验默认账号进入按钮，进行一次点击")
    desk.click(second,hit2["rect"],"默认账号进入")
    stable=0;last=None;end=time.monotonic()+timeout
    while not desk.stop() and time.monotonic()<end:
        time.sleep(.35)
        if refresh:
            try:refresh()
            except ControlBlocked:continue
        try:obs,rows,(mode,hit)=read()
        except (ControlBlocked,Reobserve):continue
        if mode=="identity":raise ControlBlocked("已点击默认账号进入，但需要本人验证，不会继续点击")
        if mode=="ready":state=("ready",obs.identity,str(hit))
        elif mode=="unknown" and rows and (obs.identity!=second.identity or obs.box!=second.box):
            # Real replacement window or geometry change from login to main
            # view: verify that the application moved on, not account success.
            state=("entered",obs.identity,tuple(obs.box))
        else:
            stable=0;last=None;continue
        stable=stable+1 if state==last else 1;last=state
        if stable>=2:
            progress("已确认默认进入后的同一应用真实窗口；继续观察任务")
            return state[0]
    raise ControlBlocked("默认进入按钮已点击一次，但未核验新的主界面；不重复登录")
