from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Dict, List, Optional

import simpy


SECONDS_PER_DAY = 24 * 60 * 60


@dataclass
class TankSimulationConfig:
	initial_water_temperature_c: float = 22.0
	initial_plant_biomass: float = 1.0
	tank_volume_l: float = 11.0
	water_density_kg_per_l: float = 1.0
	water_specific_heat_j_per_kg_c: float = 4186.0
	room_temperature_mean_c: float = 20.0
	room_temperature_daily_swing_c: float = 3.0
	room_light_peak_lux: float = 15000.0
	room_light_transmission: float = 0.18
	grow_light_lux: float = 9000.0
	heater_power_w: float = 25.0
	heater_efficiency: float = 0.9
	heat_loss_w_per_c: float = 2.3
	# Legacy coefficient kept for backward compatibility if used by callers.
	heat_exchange_per_hour: float = 0.18
	sample_interval_s: int = 300
	sunrise_hour: float = 6.0
	sunset_hour: float = 18.0
	growth_saturation_lux: float = 9000.0
	plant_growth_per_day: float = 0.08
	optimal_growth_temperature_c: float = 24.0
	growth_temperature_tolerance_c: float = 7.0


@dataclass
class TankSnapshot:
	time_s: float
	room_temperature_c: float
	room_light_lux: float
	water_temperature_c: float
	total_light_lux: float
	heater_on: bool
	grow_light_on: bool
	plant_biomass: float


@dataclass
class SimpleTankController:
	heater_on_below_c: float = 23.0
	heater_off_above_c: float = 24.5
	target_light_window_start_hour: float = 7.0
	target_light_window_end_hour: float = 20.0
	minimum_total_light_lux: float = 6500.0

	def update(self, simulation: "FishTankSimulation") -> None:
		water_temperature = simulation.state.water_temperature_c
		if water_temperature <= self.heater_on_below_c:
			simulation.heater_on = True
		elif water_temperature >= self.heater_off_above_c:
			simulation.heater_on = False

		hour = simulation.hour_of_day()
		within_photoperiod = (
			self.target_light_window_start_hour
			<= hour
			< self.target_light_window_end_hour
		)
		if within_photoperiod and simulation.total_light_lux() < self.minimum_total_light_lux:
			simulation.grow_light_on = True
		else:
			simulation.grow_light_on = False


class FishTankSimulation:
	def __init__(
		self,
		config: Optional[TankSimulationConfig] = None,
		controller: Optional[SimpleTankController] = None,
		env: Optional[simpy.Environment] = None,
	) -> None:
		self.config = config or TankSimulationConfig()
		self.env = env or simpy.Environment()
		self.controller = controller
		self.heater_on = False
		self.grow_light_on = False
		self.state = TankSnapshot(
			time_s=0.0,
			room_temperature_c=self.config.room_temperature_mean_c,
			room_light_lux=0.0,
			water_temperature_c=self.config.initial_water_temperature_c,
			total_light_lux=0.0,
			heater_on=False,
			grow_light_on=False,
			plant_biomass=self.config.initial_plant_biomass,
		)
		self.history: List[TankSnapshot] = []
		self.env.process(self._room_process())
		self.env.process(self._tank_process())
		self._record_snapshot()

	def _water_thermal_mass_j_per_c(self) -> float:
		return (
			self.config.tank_volume_l
			* self.config.water_density_kg_per_l
			* self.config.water_specific_heat_j_per_kg_c
		)

	def _effective_heat_loss_w_per_c(self) -> float:
		"""Convert the legacy exchange coefficient to W/C if no explicit value is set."""
		heat_loss = self.config.heat_loss_w_per_c
		if heat_loss > 0.0:
			return heat_loss
		return (
			self.config.heat_exchange_per_hour
			* self._water_thermal_mass_j_per_c()
			/ 3600.0
		)

	def set_controls(self, *, heater_on: Optional[bool] = None, grow_light_on: Optional[bool] = None) -> None:
		if heater_on is not None:
			self.heater_on = heater_on
		if grow_light_on is not None:
			self.grow_light_on = grow_light_on

	def run_for_seconds(self, duration_s: float) -> List[TankSnapshot]:
		target_time = self.env.now + duration_s
		self.env.run(until=target_time)
		return self.history

	def run_for_hours(self, duration_h: float) -> List[TankSnapshot]:
		return self.run_for_seconds(duration_h * 3600.0)

	def snapshot(self) -> TankSnapshot:
		return self.history[-1]

	def snapshot_dict(self) -> Dict[str, float | bool]:
		return asdict(self.snapshot())

	def hour_of_day(self) -> float:
		return (self.env.now % SECONDS_PER_DAY) / 3600.0

	def daylight_fraction(self, time_s: Optional[float] = None) -> float:
		current_time = self.env.now if time_s is None else time_s
		hour = (current_time % SECONDS_PER_DAY) / 3600.0
		if hour <= self.config.sunrise_hour or hour >= self.config.sunset_hour:
			return 0.0

		day_progress = (hour - self.config.sunrise_hour) / (
			self.config.sunset_hour - self.config.sunrise_hour
		)
		return max(0.0, math.sin(math.pi * day_progress))

	def total_light_lux(self) -> float:
		grow_light = self.config.grow_light_lux if self.grow_light_on else 0.0
		transmitted_room_light = self.state.room_light_lux * self.config.room_light_transmission
		return transmitted_room_light + grow_light

	def _room_process(self):
		while True:
			daylight = self.daylight_fraction()
			room_temperature = (
				self.config.room_temperature_mean_c
				+ self.config.room_temperature_daily_swing_c
				* math.sin((2.0 * math.pi * self.env.now / SECONDS_PER_DAY) - (math.pi / 2.0))
				+ daylight
			)
			self.state.room_temperature_c = room_temperature
			self.state.room_light_lux = daylight * self.config.room_light_peak_lux
			yield self.env.timeout(self.config.sample_interval_s)

	def _tank_process(self):
		while True:
			if self.controller is not None:
				self.controller.update(self)

			dt_s = float(self.config.sample_interval_s)
			thermal_mass = self._water_thermal_mass_j_per_c()
			heat_loss_w_per_c = self._effective_heat_loss_w_per_c()
			ambient_power_w = (
				heat_loss_w_per_c
				* (self.state.room_temperature_c - self.state.water_temperature_c)
			)
			heater_power_w = (
				self.config.heater_power_w * self.config.heater_efficiency
				if self.heater_on
				else 0.0
			)
			net_energy_j = (ambient_power_w + heater_power_w) * dt_s
			water_temperature = self.state.water_temperature_c + (net_energy_j / thermal_mass)
			total_light = self.total_light_lux()

			light_factor = min(total_light / self.config.growth_saturation_lux, 1.0)
			temperature_error = abs(water_temperature - self.config.optimal_growth_temperature_c)
			temperature_factor = max(
				0.0,
				1.0 - (temperature_error / self.config.growth_temperature_tolerance_c),
			)
			growth_gain = (
				self.config.plant_growth_per_day
				* (self.config.sample_interval_s / SECONDS_PER_DAY)
				* light_factor
				* temperature_factor
			)

			self.state.water_temperature_c = water_temperature
			self.state.total_light_lux = total_light
			self.state.heater_on = self.heater_on
			self.state.grow_light_on = self.grow_light_on
			self.state.plant_biomass += growth_gain
			self._record_snapshot()
			yield self.env.timeout(self.config.sample_interval_s)

	def _record_snapshot(self) -> None:
		self.state.time_s = self.env.now
		self.history.append(
			TankSnapshot(
				time_s=self.state.time_s,
				room_temperature_c=round(self.state.room_temperature_c, 3),
				room_light_lux=round(self.state.room_light_lux, 3),
				water_temperature_c=round(self.state.water_temperature_c, 3),
				total_light_lux=round(self.total_light_lux(), 3),
				heater_on=self.heater_on,
				grow_light_on=self.grow_light_on,
				plant_biomass=round(self.state.plant_biomass, 6),
			)
		)


def simulate_tank(
	duration_hours: float = 48.0,
	config: Optional[TankSimulationConfig] = None,
	controller: Optional[SimpleTankController] = None,
) -> List[TankSnapshot]:
	simulation = FishTankSimulation(config=config, controller=controller)
	return simulation.run_for_hours(duration_hours)


def _format_snapshot(snapshot: TankSnapshot) -> str:
	hour = snapshot.time_s / 3600.0
	return (
		f"t={hour:5.1f}h  room={snapshot.room_temperature_c:4.1f}C  "
		f"water={snapshot.water_temperature_c:4.1f}C  "
		f"light={snapshot.total_light_lux:7.0f} lux  "
		f"plants={snapshot.plant_biomass:0.3f}  "
		f"heater={'on' if snapshot.heater_on else 'off'}  "
		f"grow_light={'on' if snapshot.grow_light_on else 'off'}"
	)


def main() -> None:
	simulation = FishTankSimulation(controller=SimpleTankController())
	#simulation = FishTankSimulation()
	simulation.run_for_hours(48)
	hourly_snapshots = simulation.history[:: max(int(3600 / simulation.config.sample_interval_s), 1)]
	for snapshot in hourly_snapshots:
		print(_format_snapshot(snapshot))


if __name__ == "__main__":
	main()
