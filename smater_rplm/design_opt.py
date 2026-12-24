"""Fixed, bounded optimization models. PASS checks a candidate, never global optimality."""
from math import isfinite
from tempfile import TemporaryDirectory


def example(engine: str, model=None) -> dict:
    """Synthetic cantilever, conductor or nondimensional topology problem."""
    if engine == "openmdao" and model == "electrothermal":
        return dict(model=model, length_m=10., current_A=40., density_kg_m3=8960.,
                    ambient_K=293.15, resistivity_ambient_ohm_m=1.724e-8, alpha_per_K=.00393,
                    thermal_resistance_K_W=2., max_temperature_K=353.15,
                    max_voltage_drop_V=.65, area_bounds_mm2=[1., 20.])
    if model is not None:
        raise ValueError("Unknown optimization model")
    if engine in ("openmdao", "pyoptsparse"):
        return dict(span_m=2., tip_load_N=1000., density_kg_m3=7800., young_Pa=200e9,
                    allowable_Pa=150e6, max_deflection_m=.01,
                    width_bounds_m=[.02, .08], height_bounds_m=[.04, .16])
    if engine == "pymoto":
        return dict(nx=16, ny=8, volume_fraction=.5, iterations=20)
    raise ValueError("Unknown optimization engine")


def _validate(engine, spec):
    if not isinstance(spec, dict) or spec.keys() != example(engine, spec.get("model")).keys():
        raise ValueError("Expected exactly the fields in the engine example")
    for key, val in spec.items():
        if key == "model":
            continue
        if key in ("nx", "ny", "iterations"):
            minimum, maximum = {"nx": (4, 40), "ny": (2, 20), "iterations": (1, 80)}[key]
            if type(val) is not int or not minimum <= val <= maximum:
                raise ValueError(f"{key} must be an integer in [{minimum}, {maximum}]")
            continue
        bounds = key.endswith(("_bounds_m", "_bounds_mm2"))
        vals = val if bounds else [val]
        if (not isinstance(vals, list) or len(vals) != (2 if bounds else 1)
                or any(type(v) not in (int, float) or not 1e-9 <= v <= 1e15 for v in vals)
                or (bounds and vals[0] >= vals[1])):
            raise ValueError(f"Invalid positive value or increasing bounds for {key}")
        if key == "volume_fraction" and not .2 <= val <= .9:
            raise ValueError("volume_fraction must be in [0.2, 0.9]")


def _responses(s, b, h, m):
    """Root stress and tip displacement with uniform self-weight, plus partials wrt b,h,m."""
    length, force = s["span_m"], s["tip_load_N"]
    bending = 6 * length / (b * h**2)
    flexibility = length**3 / (s["young_Pa"] * b * h**3)
    stress = bending * (force + 9.81 * m / 2)
    disp = flexibility * (4 * force + 1.5 * 9.81 * m)
    return (stress, disp), ((-stress/b, -2*stress/h, bending*9.81/2),
                            (-disp/b, -3*disp/h, flexibility*1.5*9.81))


def _check_beam(s, b, h):
    """Recheck using section properties and distributed-load formulas in SI."""
    length, force = s["span_m"], s["tip_load_N"]
    mass = s["density_kg_m3"] * b * h * length
    q = mass * 9.81 / length
    inertia = b * h**3 / 12
    stress = (force*length + q*length**2/2) * h / (2*inertia)
    disp = (force*length**3/3 + q*length**4/8) / (s["young_Pa"] * inertia)
    if not all(map(isfinite, (b, h, mass, stress, disp))):
        return dict(status="FAIL", reason="Nonfinite beam candidate")
    ok = all(lo*(1-1e-7) <= x <= hi*(1+1e-7) for x, (lo, hi) in
             [(b, s["width_bounds_m"]), (h, s["height_bounds_m"])])
    ok &= stress <= s["allowable_Pa"] * (1+1e-7) and disp <= s["max_deflection_m"] * (1+1e-7)
    return dict(status="PASS" if ok else "FAIL", width_m=b, height_m=h, mass_kg=mass,
                stress_Pa=stress, deflection_m=disp,
                model="Elastic rectangular cantilever, tip load + self-weight, small deflection")


def _openmdao(s):
    import openmdao.api as om

    class Mass(om.ExplicitComponent):
        def setup(self):
            self.add_input("b", units="m")
            self.add_input("h", units="m")
            self.add_output("mass", units="kg")
            self.declare_partials("mass", ["b", "h"])

        def compute(self, inputs, outputs):
            outputs["mass"] = factor * inputs["b"] * inputs["h"]

        def compute_partials(self, inputs, jac):
            jac["mass", "b"] = factor * inputs["h"]
            jac["mass", "h"] = factor * inputs["b"]

    class Mechanics(om.ExplicitComponent):
        def setup(self):
            self.add_input("b", units="m")
            self.add_input("h", units="m")
            self.add_input("mass", units="kg")
            self.add_output("stress", units="Pa")
            self.add_output("disp", units="m")
            self.declare_partials("*", "*")

        def compute(self, inputs, outputs):
            outputs["stress"], outputs["disp"] = _responses(s, inputs["b"], inputs["h"], inputs["mass"])[0]

        def compute_partials(self, inputs, jac):
            jacobian = _responses(s, inputs["b"], inputs["h"], inputs["mass"])[1]
            for name, row in zip(("stress", "disp"), jacobian):
                for var, derivative in zip(("b", "h", "mass"), row):
                    jac[name, var] = derivative

    factor = s["density_kg_m3"] * s["span_m"]
    with TemporaryDirectory() as directory:
        prob = om.Problem(reports=False, work_dir=directory)
        try:
            model = prob.model
            model.add_subsystem("geometry", Mass(), promotes=["*"])
            model.add_subsystem("elastic", Mechanics(), promotes=["*"])
            for name, (lo, hi) in zip(("b", "h"), (s["width_bounds_m"], s["height_bounds_m"])):
                model.set_input_defaults(name, val=hi, units="m")
                model.add_design_var(name, lower=lo, upper=hi, ref=hi)
            model.add_objective("mass", ref=factor*s["width_bounds_m"][1]*s["height_bounds_m"][1])
            for out, limit in (("stress", s["allowable_Pa"]), ("disp", s["max_deflection_m"])):
                model.add_constraint(out, upper=limit, ref=limit)
            prob.driver = om.ScipyOptimizeDriver(optimizer="SLSQP", tol=1.e-10, maxiter=100, disp=False)
            prob.setup()
            result = prob.run_driver()
            if not result.success:
                return dict(status="UNKNOWN", reason="SLSQP did not converge")
            return _check_beam(s, prob.get_val("b").item(), prob.get_val("h").item())
        finally:
            prob.cleanup()


def _pyoptsparse(s):
    from pyoptsparse import Optimization, SLSQP

    factor = s["density_kg_m3"] * s["span_m"]
    lower_b, upper_b = s["width_bounds_m"]
    lower_h, upper_h = s["height_bounds_m"]
    scale = factor * upper_b * upper_h

    def objective(x):
        b, h = x["b"], x["h"]
        mass = factor * b * h
        stress, disp = _responses(s, b, h, mass)[0]
        return dict(mass=mass/scale, stress=stress/s["allowable_Pa"],
                    disp=disp/s["max_deflection_m"]), False

    def sensitivity(x, funcs):
        b, h = x["b"], x["h"]
        rows = _responses(s, b, h, factor*b*h)[1]
        jac = {"mass": dict(b=factor*h/scale, h=factor*b/scale)}
        for name, limit, (db, dh, dm) in zip(("stress", "disp"),
                (s["allowable_Pa"], s["max_deflection_m"]), rows):
            jac[name] = dict(b=(db + dm*factor*h)/limit, h=(dh + dm*factor*b)/limit)
        return jac, False

    problem = Optimization("Cantilever sizing", objective)
    problem.addVar("b", lower=lower_b, upper=upper_b, value=upper_b, scale=1/upper_b)
    problem.addVar("h", lower=lower_h, upper=upper_h, value=upper_h, scale=1/upper_h)
    problem.addObj("mass")
    problem.addCon("stress", upper=1.)
    problem.addCon("disp", upper=1.)
    solve = SLSQP(options={"IPRINT": -1, "MAXIT": 100, "ACC": 1.e-10})
    result = solve(problem, sens=sensitivity)
    if result.optInform["value"] != 0:
        return dict(status="UNKNOWN", reason=str(result.optInform["text"]))
    return _check_beam(s, float(result.xStar["b"]), float(result.xStar["h"]))


def _pymoto(s):
    import numpy as np
    import pymoto as pm

    nx, ny, volume = s["nx"], s["ny"], s["volume_fraction"]
    domain = pm.VoxelDomain(nx, ny)
    left = 2 * domain.nodes[0, :, 0]
    load = np.zeros(2 * domain.nnodes)
    load[2 * domain.nodes[nx, ny//2, 0] + 1] = -1.
    x = pm.Signal("density", state=np.full(nx*ny, volume))
    with pm.Network() as net:
        density = pm.FilterConv(domain, radius=1.5)(x)
        modulus = pm.MathExpression("0.000001 + 0.999999*inp0^3")(density)
        matrix = pm.AssembleStiffness(domain, bc=np.r_[left, left+1], plane="stress")(modulus)
        displacement = pm.LinSolve(symmetric=True, positive_definite=True)(matrix, load)
        compliance = pm.EinSum("i,i->")(displacement, load)
        # Scale to keep OC's multiplier search bracket valid even on slender grids.
        objective = pm.Scaling(scaling=100.)(compliance)
    initial = float(compliance.state)
    pm.minimize_oc(x, objective, function=net, maxit=s["iterations"], verbosity=0, l1l2tol=1e-8)
    net.response()
    rho = density.state
    residual = float(np.max(np.abs(matrix.state @ displacement.state - load)))
    energy = float(load @ displacement.state)
    if not (np.isfinite(rho).all() and all(map(isfinite, (residual, energy, initial)))):
        return dict(status="FAIL", reason="Nonfinite topology analysis")
    ok = (rho.min() >= -1e-8 and rho.max() <= 1+1e-8 and rho.mean() <= volume+1e-5
          and residual < 1e-6 and 0 < energy <= initial)
    return dict(status="PASS" if ok else "FAIL", compliance=energy, initial_compliance=initial,
                residual=residual, volume_fraction=float(rho.mean()), density=rho.reshape(ny, nx).tolist(),
                model="Nondimensional plane stress, unit cells, E=1, nu=0.3, clamped left, "
                      "unit downward right load at row ny//2, bottom row first, filtered SIMP + OC")


def execute(engine: str, spec: dict) -> dict:
    """Run only reviewed optimization models. Missing backends and convergence issues are unknown."""
    try:
        _validate(engine, spec)
    except ValueError as exc:
        return dict(engine=engine, status="FAIL", reason=str(exc))
    try:
        if spec.get("model") == "electrothermal":
            return dict(engine=engine, **_electrothermal(spec))
        if engine != "pymoto":
            # Both stress and deflection decrease monotonically as either dimension grows.
            test = _check_beam(spec, spec["width_bounds_m"][1], spec["height_bounds_m"][1])
            if test["status"] == "FAIL":
                return dict(engine=engine, **test, reason="Largest section violates limits")
        run = {"openmdao": _openmdao, "pyoptsparse": _pyoptsparse, "pymoto": _pymoto}[engine]
        return dict(engine=engine, **run(spec))
    except Exception as exc:
        return dict(engine=engine, status="UNKNOWN", reason=f"{engine}: {type(exc).__name__}: {exc}"[:400])


def _electrothermal(s):
    """Size a uniform, current-driven conductor with lumped, constant heat rejection."""
    ambient, limit = s["ambient_K"], s["max_temperature_K"]
    current, theta = s["current_A"], s["thermal_resistance_K_W"]
    alpha, drop_limit = s["alpha_per_K"], s["max_voltage_drop_V"]
    lo, hi = s["area_bounds_mm2"]
    # With area in mm², the cold resistance is k/area. At equilibrium
    # R = k/(area - critical), and the loop gain must be below one.
    k = s["resistivity_ambient_ohm_m"] * s["length_m"] * 1e6
    critical = k * theta * current**2 * alpha
    if hi <= critical or limit <= ambient:
        return dict(status="FAIL", reason="No stable permitted temperature at positive current")
    max_r = min(drop_limit / current, (limit - ambient) / (theta * current**2))
    if k/(hi - critical) > max_r:
        return dict(status="FAIL", reason="Largest area violates voltage or temperature limit")
    # Keep Newton iterates away from the singularity without excluding any feasible area.
    floor = max(lo, critical + .5*k/max_r)
    mass_factor = s["density_kg_m3"] * s["length_m"] * 1e-6

    import openmdao.api as om

    class Electrical(om.ExplicitComponent):
        def setup(self):
            self.add_input("area", val=hi, units="mm**2")
            self.add_input("temperature", val=ambient, units="K")
            self.add_output("mass", units="kg")
            self.add_output("drop", units="V")
            self.add_output("loss", units="W")
            self.declare_partials("mass", "area", val=mass_factor)
            self.declare_partials(["drop", "loss"], ["area", "temperature"])

        def compute(self, inputs, outputs):
            resistance = k * (1 + alpha*(inputs["temperature"] - ambient)) / inputs["area"]
            outputs["drop"] = current * resistance
            outputs["loss"] = current**2 * resistance
            outputs["mass"] = mass_factor * inputs["area"]

        def compute_partials(self, inputs, jac):
            area = inputs["area"]
            for name, factor in (("drop", current), ("loss", current**2)):
                jac[name, "area"] = -factor*k*(1 + alpha*(inputs["temperature"] - ambient))/area**2
                jac[name, "temperature"] = factor*k*alpha/area

    class Cooling(om.ExplicitComponent):
        def setup(self):
            self.add_input("loss", units="W")
            self.add_output("temperature", val=ambient, units="K")
            self.declare_partials("temperature", "loss", val=theta)

        def compute(self, inputs, outputs):
            outputs["temperature"] = ambient + theta*inputs["loss"]

    with TemporaryDirectory() as directory:
        problem = om.Problem(reports=False, work_dir=directory)
        try:
            model = problem.model
            loop = model.add_subsystem("conductor", om.Group(), promotes=["*"])
            loop.add_subsystem("wire", Electrical(), promotes=["*"])
            loop.add_subsystem("cooling", Cooling(), promotes=["*"])
            loop.nonlinear_solver = om.NewtonSolver(solve_subsystems=True, maxiter=10, iprint=0,
                                                    err_on_non_converge=True)
            loop.linear_solver = om.DirectSolver()
            model.add_design_var("area", lower=floor, upper=hi, ref=hi)
            model.add_objective("mass", ref=mass_factor*hi)
            model.add_constraint("drop", upper=drop_limit, ref=drop_limit)
            model.add_constraint("temperature", upper=limit, ref0=ambient, ref=limit)
            problem.driver = om.ScipyOptimizeDriver(optimizer="SLSQP", tol=1e-10, maxiter=100, disp=False)
            problem.setup()
            if not problem.run_driver().success:
                return dict(status="UNKNOWN", reason="Electrothermal SLSQP did not converge")
            area, temp, drop, loss, mass = (problem.get_val(key).item() for key in
                                            ("area", "temperature", "drop", "loss", "mass"))
        finally:
            problem.cleanup()

    if not (lo*(1-1e-7) <= area <= hi*(1+1e-7) and area > critical):
        return dict(status="FAIL", reason="Unstable or out-of-bounds area")
    resistance = k/(area - critical)
    checks = [(temp - ambient, theta*current**2*resistance), (drop, current*resistance),
              (loss, current**2*resistance), (mass, area*mass_factor)]
    if (resistance > max_r*(1+1e-7) or
            any(not (isfinite(x) and x > 0 and abs(x-y) <= 1e-7*y) for x, y in checks)):
        return dict(status="FAIL", reason="Electrothermal equilibrium or constraint check failed")
    return dict(status="PASS", model="electrothermal", area_mm2=area, mass_kg=mass,
                voltage_drop_V=drop, temperature_K=temp, resistance_ohm=resistance,
                loss_W=loss, feedback_gain=critical/area)
