from __future__ import annotations

from ..mcp_execution import SessionToolRegistrar
from ..mcp_execution import require_session_tool_registrar
from ..session import SessionState
from ..tools.svd import svd_get_registers as _svd_get_registers
from ..tools.svd import svd_list_peripherals as _svd_list_peripherals
from ..tools.svd import svd_load as _svd_load
from ..tools.svd import svd_read_peripheral as _svd_read_peripheral
from ..tools.svd import svd_write_field as _svd_write_field
from ..tools.svd import svd_write_register as _svd_write_register


def register_svd_tools(registrar: SessionToolRegistrar, session: SessionState) -> None:
    require_session_tool_registrar(registrar)
    @registrar.tool()
    async def svd_load(svd_path: str | None = None) -> dict:
        """Load a CMSIS-SVD file to enable peripheral register interpretation.

        With svd_path: load that file directly. Without it: search the local
        machine for an SVD matching the configured target chip — project dir,
        VS Code extensions, STM32Cube repository, Keil packs, IAR install
        (in that order). On a hit the result includes "source" (which
        location provided the file). If nothing matches, the result is
        "manual_required" with the locations tried: obtain the SVD yourself
        (vendor SDK, CMSIS pack download, or
        https://github.com/posborne/cmsis-svd-data), then call svd_load with
        the explicit path.
        """
        return _svd_load(session, svd_path=svd_path)

    @registrar.tool()
    async def svd_list_peripherals() -> dict:
        """List all peripherals in the loaded SVD (UART, SPI, I2C, GPIO, TIM, etc.)."""
        return _svd_list_peripherals(session)

    @registrar.tool()
    async def svd_get_registers(peripheral: str) -> dict:
        """Return the register layout for a peripheral without reading hardware.

        Useful to understand what registers and fields exist before reading values.
        Example: svd_get_registers('USART2')
        """
        return _svd_get_registers(session, peripheral=peripheral)

    @registrar.tool()
    async def svd_read_peripheral(peripheral: str, include_fields: bool = True) -> dict:
        """Read all register values for a peripheral and interpret each field.

        Combines hardware register reads with SVD field definitions to produce
        a structured, human-readable view of peripheral state.
        include_fields=False returns a compact view (value + interpretation
        only) — prefer it for large peripherals (12+ registers) to keep the
        response size manageable for the LLM context.
        Requires probe connected and target halted.
        Example: svd_read_peripheral('USART2')
        """
        return _svd_read_peripheral(session, peripheral=peripheral, include_fields=include_fields)

    @registrar.tool()
    async def svd_write_register(
        peripheral: str,
        register: str,
        value: int,
        confirm: bool = False,
    ) -> dict:
        """Write a 32-bit value to a peripheral register by name using SVD addressing.

        Looks up the register address from the loaded SVD, then writes the value.
        Requires SVD loaded and probe connected.
        Example: svd_write_register('USART2', 'CR1', 0x000C)
        Example: svd_write_register('GPIOA', 'ODR', 0x0001)
        """
        return _svd_write_register(
            session,
            peripheral=peripheral,
            register=register,
            value=value,
            confirm=confirm,
        )

    @registrar.tool()
    async def svd_write_field(
        peripheral: str,
        register: str,
        field: str,
        value: int,
        confirm: bool = False,
    ) -> dict:
        """Write a value to a single bit-field in a peripheral register (read-modify-write).

        Reads the current register value, updates only the target field bits, writes back.
        Safer than svd_write_register when you only want to change one field.
        Example: svd_write_field('RCC', 'CR', 'PLLON', 1)
        Example: svd_write_field('GPIOA', 'MODER', 'MODER5', 2)
        """
        return _svd_write_field(
            session,
            peripheral=peripheral,
            register=register,
            field=field,
            value=value,
            confirm=confirm,
        )
