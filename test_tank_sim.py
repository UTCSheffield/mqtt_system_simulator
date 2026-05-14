import unittest

from tank_sim import FishTankSimulation, SimpleTankController, TankSimulationConfig


class FishTankSimulationTests(unittest.TestCase):
    def test_daylight_cycle_peaks_at_midday(self):
        simulation = FishTankSimulation()
        self.assertEqual(simulation.daylight_fraction(0), 0.0)
        self.assertGreater(simulation.daylight_fraction(12 * 3600), 0.99)

    def test_heater_raises_water_temperature(self):
        config = TankSimulationConfig(
            initial_water_temperature_c=18.0,
            room_temperature_mean_c=16.0,
            room_temperature_daily_swing_c=0.0,
            sample_interval_s=300,
        )
        simulation = FishTankSimulation(config=config)
        starting_temperature = simulation.snapshot().water_temperature_c
        simulation.set_controls(heater_on=True)
        simulation.run_for_hours(4)

        self.assertGreater(simulation.snapshot().water_temperature_c, starting_temperature)

    def test_grow_light_improves_overnight_growth(self):
        config = TankSimulationConfig(
            sample_interval_s=300,
            room_light_peak_lux=0.0,
            room_temperature_daily_swing_c=0.0,
            room_temperature_mean_c=24.0,
            initial_water_temperature_c=24.0,
        )
        with_light = FishTankSimulation(config=config)
        without_light = FishTankSimulation(config=config)

        with_light.set_controls(grow_light_on=True)
        with_light.run_for_hours(8)
        without_light.run_for_hours(8)

        self.assertGreater(
            with_light.snapshot().plant_biomass,
            without_light.snapshot().plant_biomass,
        )

    def test_controller_turns_on_support_systems_when_needed(self):
        config = TankSimulationConfig(
            initial_water_temperature_c=20.0,
            room_temperature_mean_c=18.0,
            room_temperature_daily_swing_c=0.0,
            room_light_peak_lux=0.0,
            sample_interval_s=300,
        )
        simulation = FishTankSimulation(
            config=config,
            controller=SimpleTankController(
                heater_on_below_c=22.0,
                heater_off_above_c=23.0,
                minimum_total_light_lux=1000.0,
                target_light_window_start_hour=0.0,
                target_light_window_end_hour=24.0,
            ),
        )
        simulation.run_for_hours(1)

        self.assertTrue(any(snapshot.heater_on for snapshot in simulation.history))
        self.assertTrue(any(snapshot.grow_light_on for snapshot in simulation.history))


if __name__ == "__main__":
    unittest.main()