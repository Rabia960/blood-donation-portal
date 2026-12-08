import { useState, type FormEvent } from "react";
import { getCurrentLocation, loginAccount, registerAccount, type AuthUser, type GPSLocation } from "../api";

export default function AuthPage({ onAuthenticated }: { onAuthenticated: (user: AuthUser, token: string) => void }) {
  const [mode, setMode] = useState<"login" | "register">("login");
  const [role, setRole] = useState<"donor" | "patient">("donor");
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [phone, setPhone] = useState("");
  const [bloodGroup, setBloodGroup] = useState("O+");
  const [city, setCity] = useState("");
  const [age, setAge] = useState("18");
  const [gpsLocation, setGpsLocation] = useState<GPSLocation | null>(null);
  const [gpsMessage, setGpsMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function captureGps() {
    setGpsMessage("Requesting your device GPS permission…");
    try {
      const location = await getCurrentLocation();
      setGpsLocation(location);
      setGpsMessage(`Exact GPS captured (accuracy about ${Math.round(location.accuracy ?? 0)} m).`);
    } catch (err) {
      setGpsLocation(null);
      setGpsMessage(err instanceof Error ? err.message : "GPS capture failed.");
    }
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const result = mode === "login"
        ? await loginAccount(email.trim(), password)
        : await registerAccount({
            full_name: fullName.trim(), email: email.trim(), password, role,
            ...(role === "donor" ? { phone, blood_group: bloodGroup, city: city.trim(), age: Number(age), latitude: gpsLocation?.latitude ?? null, longitude: gpsLocation?.longitude ?? null } : {}),
          });
      onAuthenticated(result.user, result.access_token);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  return <main className="flex min-h-screen items-center justify-center bg-[#f7f5f2] px-4 py-10">
    <div className="grid w-full max-w-5xl overflow-hidden rounded-[28px] bg-white shadow-[0_28px_90px_rgba(40,20,20,.12)] md:grid-cols-2">
      <section className="relative flex min-h-[300px] flex-col justify-between overflow-hidden bg-gradient-to-br from-[#a90e27] via-[#c51b35] to-[#e34b56] p-8 text-white md:min-h-[650px] md:p-12">
        <div className="absolute -right-24 top-20 h-72 w-72 rounded-full border-[45px] border-white/10" />
        <div className="absolute -bottom-32 -left-24 h-80 w-80 rounded-full border-[55px] border-white/10" />
        <div className="relative flex items-center gap-3"><div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-white/15 text-2xl">♥</div><div><div className="text-2xl font-black tracking-tight">LifeFlow</div><div className="text-[10px] font-bold uppercase tracking-[.25em] text-white/70">Blood Network</div></div></div>
        <div className="relative my-12"><p className="mb-4 text-xs font-extrabold uppercase tracking-[.22em] text-white/70">Every drop matters</p><h1 className="max-w-md text-4xl font-black leading-[1.08] tracking-tight md:text-5xl">One account.<br/>A stronger chain<br/>of life.</h1><p className="mt-5 max-w-sm text-sm leading-6 text-white/80">Connect with donors, find blood availability and help your community when every moment counts.</p></div>
        <p className="relative text-xs text-white/65">LifeFlow · Blood Donation & Emergency Network</p>
      </section>
      <section className="flex items-center justify-center p-7 md:p-12">
        <form onSubmit={submit} className="w-full max-w-sm space-y-5">
          <div><p className="text-xs font-extrabold uppercase tracking-[.2em] text-[#c51b35]">Welcome to LifeFlow</p><h2 className="mt-2 text-3xl font-black tracking-tight text-stone-900">{mode === "login" ? "Sign in" : "Create account"}</h2><p className="mt-2 text-sm text-stone-500">{mode === "login" ? "Enter your details to continue." : "Join the LifeFlow blood donation network."}</p></div>
          <div className="grid grid-cols-2 rounded-xl bg-stone-100 p-1"><button type="button" onClick={() => {setMode("login");setError("");}} className={`rounded-lg py-2.5 text-sm font-bold ${mode === "login" ? "bg-white text-stone-900 shadow-sm" : "text-stone-500"}`}>Login</button><button type="button" onClick={() => {setMode("register");setError("");}} className={`rounded-lg py-2.5 text-sm font-bold ${mode === "register" ? "bg-white text-stone-900 shadow-sm" : "text-stone-500"}`}>Sign up</button></div>
          {mode === "register" && <><label className="block text-xs font-bold text-stone-600">I am joining as</label><div className="grid grid-cols-2 gap-2">{(["donor","patient"] as const).map(item => <button key={item} type="button" onClick={() => setRole(item)} className={`rounded-xl border p-3 text-sm font-bold capitalize ${role === item ? "border-[#c51b35] bg-red-50 text-[#b8142d]" : "border-stone-200 text-stone-500"}`}>{item}</button>)}</div><Field label="Full name" value={fullName} onChange={setFullName} placeholder="Your full name" required /> </>}
          <Field label="Email address" value={email} onChange={setEmail} type="email" placeholder="you@example.com" required />
          <Field label="Password" value={password} onChange={setPassword} type="password" placeholder={mode === "register" ? "At least 8 characters" : "Enter your password"} required />
          {mode === "register" && role === "donor" && <><Field label="Phone number" value={phone} onChange={setPhone} placeholder="Mobile number" required /><div className="grid grid-cols-2 gap-3"><label className="block text-xs font-bold text-stone-600">Blood group<select value={bloodGroup} onChange={e=>setBloodGroup(e.target.value)} className="mt-2 w-full rounded-xl border border-stone-200 bg-white p-3 text-sm"><option>A+</option><option>A-</option><option>B+</option><option>B-</option><option>AB+</option><option>AB-</option><option>O+</option><option>O-</option></select></label><Field label="Age" value={age} onChange={setAge} type="number" required /></div><Field label="City" value={city} onChange={setCity} placeholder="Your city" required /><div className="rounded-xl border border-stone-200 p-3"><button type="button" onClick={captureGps} className="w-full rounded-lg border border-[#c51b35] px-3 py-2.5 text-sm font-bold text-[#b8142d]">{gpsLocation ? "Refresh exact GPS" : "Capture exact GPS location"}</button><p className="mt-2 text-xs text-stone-500">{gpsMessage || "Allow location access to calculate accurate nearby distances. You can do this later too."}</p></div></>}
          {error && <p role="alert" className="rounded-xl bg-red-50 p-3 text-sm font-medium text-red-700">{error}</p>}
          <button disabled={busy} className="w-full rounded-xl bg-[#c51b35] px-5 py-3.5 text-sm font-extrabold text-white shadow-lg shadow-red-900/15 transition hover:bg-[#a90e27] disabled:cursor-wait disabled:opacity-60">{busy ? "Please wait…" : mode === "login" ? "Sign in to LifeFlow →" : "Create my account →"}</button>
          {mode === "login" && <p className="text-center text-xs text-stone-400">Admin accounts sign in using the authorized administrator email.</p>}
          {mode === "register" && <p className="text-center text-xs leading-5 text-stone-400">Admin and blood centre accounts cannot be created through public sign-up.</p>}
        </form>
      </section>
    </div>
  </main>;
}

function Field({label,value,onChange,placeholder,type="text",required=false}:{label:string;value:string;onChange:(value:string)=>void;placeholder?:string;type?:string;required?:boolean}) {
  return <label className="block text-xs font-bold text-stone-600">{label}<input type={type} value={value} onChange={e=>onChange(e.target.value)} placeholder={placeholder} required={required} min={type==="number"?18:undefined} max={type==="number"?65:undefined} minLength={type==="password"?8:undefined} className="mt-2 w-full rounded-xl border border-stone-200 bg-white px-4 py-3 text-sm font-medium text-stone-900 outline-none transition placeholder:font-normal placeholder:text-stone-300 focus:border-[#d43a4d] focus:ring-4 focus:ring-red-50"/></label>;
}
